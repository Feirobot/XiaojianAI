"""Administrator-visible transcription history for the Hangzhou service."""
from pathlib import Path
import hashlib
import os
import queue
import sqlite3
import threading
import time

DAYS=30
MAX_ROWS=5000
PAGE=50
KEEP_SECONDS=DAYS*86400

class History:
    def __init__(self,path):
        self.path=Path(path)
        self.pending=queue.Queue(maxsize=256)
        self.thread=None
        self.lock=threading.Lock()

    def _open(self):
        fd=os.open(self.path,os.O_CREAT|os.O_RDWR,0o600)
        os.close(fd)
        db=sqlite3.connect(self.path,timeout=1)
        db.execute("PRAGMA secure_delete=ON")
        db.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, time INTEGER NOT NULL, device TEXT NOT NULL, speaker TEXT NOT NULL, text TEXT NOT NULL)")
        db.execute("CREATE INDEX IF NOT EXISTS history_time ON messages(time)")
        return db

    def start(self):
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread=threading.Thread(target=self._worker,name="xj-history",daemon=True)
                self.thread.start()

    def put(self, device, speaker, text):
        if not isinstance(device,str) or not device or not isinstance(text,str) or speaker not in ("user","assistant"):
            return
        clean=text.strip()[:3000]
        if not clean or device.lower() in ("02:00:00:4a:49:0b","xiaojian-persona-test"):
            return
        label=hashlib.sha256(device.encode("utf-8")).hexdigest()[:8]
        self.start()
        try:
            self.pending.put_nowait((int(time.time()*1000),label,speaker,clean))
        except queue.Full:
            pass  # A stalled history store must never block audio.

    def _prune(self,db):
        db.execute("DELETE FROM messages WHERE time < ?",(int((time.time()-KEEP_SECONDS)*1000),))
        db.execute("DELETE FROM messages WHERE id < COALESCE((SELECT id FROM messages ORDER BY id DESC LIMIT 1 OFFSET ?),0)",(MAX_ROWS-1,))

    def _write(self,db,item):
        ts,device,speaker,body=item
        last=db.execute("SELECT time,text FROM messages WHERE device=? AND speaker=? ORDER BY id DESC LIMIT 1",(device,speaker)).fetchone()
        if not (last and last[1]==body and 0<=ts-last[0]<=2000):
            db.execute("INSERT INTO messages(time,device,speaker,text) VALUES(?,?,?,?)",item)
        self._prune(db)

    def _worker(self):
        while True:
            try:
                db=self._open()
                try:
                    with db:
                        self._prune(db)
                finally:
                    db.close()
                break
            except (OSError,sqlite3.Error):
                time.sleep(15)
        while True:
            try:
                item=self.pending.get(timeout=3600)
            except queue.Empty:
                item=None
            try:
                db=self._open()
                try:
                    with db:
                        if item is None: self._prune(db)
                        else: self._write(db,item)
                finally:
                    db.close()
            except (OSError,sqlite3.Error):
                pass
            finally:
                if item is not None: self.pending.task_done()

    def page(self,before=None):
        if before is not None and (type(before) is not int or not 1<=before<=2**63-1):
            raise ValueError("Invalid history cursor")
        self.start()
        if not self.path.exists(): return {"messages":[],"next_before":None}
        cutoff=int((time.time()-KEEP_SECONDS)*1000)
        db=sqlite3.connect(self.path,timeout=.35)
        try:
            db.row_factory=sqlite3.Row
            rows=db.execute("SELECT id,time,device,speaker,text FROM messages WHERE id<? AND time>=? ORDER BY id DESC LIMIT ?",(before if before is not None else 2**63-1,cutoff,PAGE+1)).fetchall()
            return {"messages":[dict(r) for r in rows[:PAGE]],"next_before":rows[PAGE-1]["id"] if len(rows)>PAGE else None}
        finally:
            db.close()

history=History(Path(__file__).resolve().parent.parent/"data"/"chat_history.db")

def record(conn,speaker,text):
    if os.getenv("XJ_ADMIN")=="1":
        try: history.put(getattr(conn,"device_id",None),speaker,text)
        except (UnicodeError,RuntimeError): pass
