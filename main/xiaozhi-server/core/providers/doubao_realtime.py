"""Bridge Xiaozhi device audio to the Doubao Seeduplex Realtime WebSocket."""

import asyncio
import base64
import binascii
import json
import re
import time
import uuid

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from core.handle.abortHandle import handleAbortMessage
from core.handle.sendAudioHandle import sendAudio, send_display_message, send_tts_message
from core.chat_history import record as record_history
from core.utils.opus_encoder_utils import OpusEncoderUtils
from core.utils.util import remove_punctuation_and_length


URL = "wss://openspeech.bytedance.com/api/v3/duplex/realtime/dialogue"
MODEL = "1.2.6.1"
DEFAULT_VOICE = "zh_female_vv_uranus_bigtts"
TAG = __name__
TRANSPORT_ERRORS = (OSError, asyncio.TimeoutError, WebSocketException)
EXIT_COMMANDS = {
    "再见", "拜拜", "结束对话", "结束通话", "结束聊天", "停止对话",
    "停止聊天", "挂断", "挂断电话", "挂电话", "退下", "不聊了", "先不聊了",
}


def is_exit_command(transcript, configured_commands):
    _, text = remove_punctuation_and_length(transcript)
    if text in configured_commands or text in EXIT_COMMANDS:
        return True
    # Strip polite wrappers while preserving the rest of the sentence.
    text = re.sub(r"^(?:你好小智|你好小健|小智|小健|请你|请|帮我|能不能|可以|现在|我们|先)+", "", text)
    text = re.sub(r"(?:一下|好吗|好不好|行吗|谢谢|吧|啦|啊)+$", "", text)
    text = re.sub(r"^(结束|停止)一下(对话|通话|聊天)$", r"\1\2", text)
    return text in configured_commands or text in EXIT_COMMANDS


class DoubaoRealtime:
    def __init__(self, conn, config):
        self.conn = conn
        self.config = config
        self.ws = None
        self.reader = None
        self.playback_end = None
        self.watch = None
        self.playing = False
        self.caption = None
        self.session_closed = asyncio.Event()
        self.instructions = None
        self.encoder = None
        self.turn_active = False
        self.audio_sent = False
        self.muted = False
        self.retry_at = 0
        self.next_audio_at = 0
        self.transcript = ""
        self.ending = False

    async def _send(self, event_type, **fields):
        await self.ws.send(json.dumps(
            {"type": event_type, "event_id": uuid.uuid4().hex, **fields},
            ensure_ascii=False,
        ))

    def _record_service_error(self, message):
        err = message.get("error") or {}
        code = err.get("code", message.get("code", "")) if isinstance(err, dict) else ""
        safe_code = str(code) if str(code).isdigit() else ""
        self.retry_at = time.monotonic() + (60 if safe_code.startswith("4") else 5)
        self.conn.logger.bind(tag=TAG).warning(f"Seeduplex 返回错误 {safe_code}")

    async def _ensure_session(self):
        name = self.conn.persona_name or "小健"
        prompt = self.conn.config.get("prompt") or "请用简洁自然的中文回答。"
        instructions = f"你当前的角色名是{name}。\n{prompt}"
        audio=getattr(self.conn,"xj_audio",(self.config.get("voice") or DEFAULT_VOICE,0))
        if self.reader and not self.reader.done():
            if (self.instructions == instructions and self.last_audio == audio) or self.turn_active or self.encoder:
                return True
        if time.monotonic() < self.retry_at:
            return False
        await self.close()
        api_key = str(self.config.get("api_key") or "").strip()
        if not api_key:
            self.retry_at = time.monotonic() + 60
            self.conn.logger.bind(tag=TAG).warning("Seeduplex 缺少豆包语音 API Key")
            return False
        self.ws = await connect(URL, additional_headers={"X-Api-Key": api_key},
                                open_timeout=8, close_timeout=2)
        await self._send("session.create", session={
            "model": MODEL,
            "instructions": instructions,
            "audio": {
                "input": {"format": {"type": "pcm", "rate": 16000}},
                "output": {
                    "format": {"type": "pcm_s16le", "rate": 24000},
                    "voice": audio[0], "speed": audio[1],
                },
            },
        })
        message = json.loads(await asyncio.wait_for(self.ws.recv(), 8))
        if message.get("type") != "session.created":
            self._record_service_error(message)
            await self.close()
            return False
        self.last_audio = audio
        self.instructions = instructions
        self.session_closed.clear()
        self.reader = asyncio.create_task(self._read(self.ws))
        return True

    async def send_audio(self, pcm):
        from core import cards
        if cards.enabled:
            async with cards.locks.setdefault(self.conn, asyncio.Lock()):
                return await self._send_pcm(pcm)
        else:
            return await self._send_pcm(pcm)

    async def _send_pcm(self, pcm):
        if self.ending:
            return
        try:
            if not await self._ensure_session():
                return
            if self.muted:
                await self._send("input_audio_unmute.commit")
                self.muted = False
            for offset in range(0, len(pcm), 640):
                now = time.monotonic()
                if self.next_audio_at > now:
                    await asyncio.sleep(self.next_audio_at - now)
                chunk = pcm[offset:offset + 640]
                await self._send("input_audio_buffer.append", audio=base64.b64encode(chunk).decode("ascii"))
                self.next_audio_at = max(now, self.next_audio_at) + len(chunk) / 32000
                self.audio_sent = True
        except (*TRANSPORT_ERRORS, ValueError) as exc:
            await self._transport_failed(exc)

    async def stop_listening(self):
        if not self.reader or self.reader.done():
            return
        try:
            if self.conn.client_listen_mode == "manual" and self.audio_sent:
                await self._send("input_audio_buffer.commit")
                self.turn_active = True
            if not self.muted:
                await self._send("input_audio_mute.commit")
                self.muted = True
            self.audio_sent = False
        except TRANSPORT_ERRORS as exc:
            await self._transport_failed(exc)

    async def interrupt(self):
        try:
            if self.reader and not self.reader.done():
                await self._send("response.cancel")
        except TRANSPORT_ERRORS as exc:
            await self._transport_failed(exc)
        await self._cancel_playback()
        self.turn_active = False

    async def _transport_failed(self, exc):
        status = getattr(getattr(exc, "response", None), "status_code", None)
        self.retry_at = time.monotonic() + (60 if status in {400, 401, 403} else 5)
        self.conn.logger.bind(tag=TAG).warning(
            f"Seeduplex 连接失败 {type(exc).__name__} {status or ''}"
        )
        await self._cancel_playback()
        await self.close()

    async def _read(self, ws):
        try:
            async for frame in ws:
                message = json.loads(frame)
                event = message.get("type")
                if event == "session.closed":
                    break
                if event == "error":
                    self._record_service_error(message)
                    break
                await self._handle_event(event, message)
        except (*TRANSPORT_ERRORS, ValueError, binascii.Error) as exc:
            self.conn.logger.bind(tag=TAG).warning(f"Seeduplex 接收失败 {type(exc).__name__}")
        finally:
            if self.encoder and not self.playback_end:
                await self._cancel_playback()
            self.session_closed.set()
            self.turn_active = False

    async def _handle_event(self, event, message):
        if self.ending:
            return
        if event == "conversation.item.input_audio_transcription.started":
            await self._cancel_playback()
            self.transcript = ""
            self.turn_active = True
        elif event == "conversation.item.input_audio_transcription.delta":
            delta = message.get("delta")
            if isinstance(delta, str):
                # Seeduplex sends an updated hypothesis rather than a text fragment.
                self.transcript = delta
        elif event == "conversation.item.input_audio_transcription.completed":
            transcript = message.get("text") or message.get("transcript") or self.transcript
            if isinstance(transcript, str) and transcript:
                self.conn.last_activity_time = time.time() * 1000
                await send_display_message(self.conn, transcript)
                record_history(self.conn, 'user', transcript)
                exit_requested = is_exit_command(transcript, self.conn.cmd_exit)
                self.conn.logger.bind(tag=TAG).info(f"实时语音识别完成，结束指令={exit_requested}")
                if exit_requested:
                    self.ending = True
                    await self._cancel_playback()
                    await self.conn.websocket.close()
        elif event == "response.output_audio.started":
            if not self.encoder:
                self.conn.sentence_id = uuid.uuid4().hex
                self.conn.client_abort = False
                self.encoder = OpusEncoderUtils(24000, 1, 60)
                self._arm_timeout()
        elif event == "response.output_text.done":
            text = message.get("text")
            if isinstance(text, str) and text:
                record_history(self.conn, 'assistant', text)
                if self.encoder:
                    if self.playing:
                        await send_tts_message(self.conn, "sentence_start", text)
                    else:
                        self.caption = text
        elif event == "response.output_audio.delta" and self.encoder:
            await self._play_pcm(base64.b64decode(message["delta"], validate=True))
        elif event in {"response.output_audio.done", "response.done"}:
            if self.encoder and not self.playback_end:
                await self._play_pcm(b"", end=True)
                if not self.playing:
                    self._reset_output()
                    self.turn_active = False
                    return
                self._arm_timeout()
                self.playback_end = asyncio.create_task(self._finish_playback())
            self.turn_active = False
        elif event == "response.canceled":
            await self._cancel_playback()

    async def _play_pcm(self, audio, end=False):
        packets = []
        self.encoder.encode_pcm_to_opus_stream(audio, end, packets.append)
        if packets:
            self._arm_timeout()
            if not self.playing:
                self.playing = True
                self.conn.client_is_speaking = True
                await send_tts_message(self.conn, "start")
                if self.caption:
                    await send_tts_message(self.conn, "sentence_start", self.caption)
            await sendAudio(self.conn, packets)
            if self.conn.client_listen_mode != "realtime" and not self.muted:
                await self._send("input_audio_mute.commit")
                self.muted = True

    def _reset_output(self):
        if self.watch:
            self.watch.cancel()
        self.watch = self.caption = self.encoder = self.playback_end = None
        self.playing = False

    def _arm_timeout(self):
        if self.watch:
            self.watch.cancel()
        self.watch = asyncio.create_task(self._guard(self.encoder))

    async def _guard(self, encoder):
        while self.encoder is encoder:
            controller = getattr(self.conn, "audio_rate_controller", None)
            queued = len(getattr(controller, "queue", ()))
            await asyncio.sleep(5)
            if self.encoder is not encoder:
                return
            if len(getattr(controller, "queue", ())) < queued:
                continue
            self.watch = None
            self.conn.logger.bind(tag=TAG).warning("Seeduplex playback stalled, resetting")
            self.turn_active = False
            await self._cancel_playback()
            return

    async def _finish_playback(self):
        try:
            await send_tts_message(self.conn, "stop")
        except TRANSPORT_ERRORS:
            pass
        finally:
            self._reset_output()

    async def _cancel_playback(self):
        had_playback = self.playing
        if self.playback_end:
            self.playback_end.cancel()
            await asyncio.gather(self.playback_end, return_exceptions=True)
        self._reset_output()
        if had_playback:
            await handleAbortMessage(self.conn)

    async def close(self):
        if not self.ws:
            return
        await self._cancel_playback()
        try:
            if self.reader and not self.reader.done():
                await self._send("session.close")
                await asyncio.wait_for(self.session_closed.wait(), 1)
        except TRANSPORT_ERRORS:
            pass
        finally:
            if self.reader:
                self.reader.cancel()
                await asyncio.gather(self.reader, return_exceptions=True)
            if self.playback_end:
                self.playback_end.cancel()
                await asyncio.gather(self.playback_end, return_exceptions=True)
            await self.ws.close()
            self.ws = self.reader = self.encoder = None
            self.audio_sent = self.muted = self.turn_active = False
            self.next_audio_at = 0
            self.transcript = ""
