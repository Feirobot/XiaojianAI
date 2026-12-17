"""Build ESP-SR resource packs for admin-selected wake words. No automatic reboot."""
import asyncio
import json
import os
from pathlib import Path
import re
import secrets
import struct
import time
from urllib.parse import urlsplit
from aiohttp import web

ROOT=Path(__file__).resolve().parent.parent/'data'/'wakewords'
SOURCE=ROOT/'source'
PACKS=ROOT/'packages'
def configured_asset_origin():
    raw = os.environ.get('XJ_ASSET_ORIGIN', '').rstrip('/')
    try:
        parsed = urlsplit(raw)
        if parsed.scheme == 'https' and parsed.hostname and not any(
            (parsed.username, parsed.password, parsed.path, parsed.query, parsed.fragment)
        ) and not any(c.isspace() for c in raw):
            parsed.port  # Reject an invalid number without accepting malformed URLs.
            return raw
    except ValueError:
        pass
    raise WakeError('服务器未配置有效的 HTTPS 唤醒资源地址。')
BASE={'label':'你好小智','pinyin':'ni hao xiao zhi'}
TTL=24*3600
MAX_SIZE=8*1024*1024
MAX_WORDS=5

class WakeError(ValueError):
    pass

def clean(label,phrase):
    if not isinstance(label,str) or not isinstance(phrase,str):raise WakeError("请输入中文唤醒词和拼音。")
    label=label.strip()
    pinyin=' '.join(phrase.lower().strip().split())
    if not re.fullmatch(r'[\u3400-\u9fff]{3,7}',label):
        raise WakeError("唤醒词须为 3 至 7 个汉字。")
    if len(pinyin)>48 or not re.fullmatch(r'[a-z]{1,6}(?: [a-z]{1,6}){2,6}',pinyin) or len(pinyin.split())!=len(label):
        raise WakeError("每个汉字对应一个不带声调的拼音，用空格分隔。")
    return {'label':label,'pinyin':pinyin}

def asset_read(b):
    if not 12<=len(b)<=MAX_SIZE:raise WakeError('资源包大小不正确。')
    count,crc,size=struct.unpack_from('<III',b)
    raw=b[12:]
    if not 1<=count<=2048 or size!=len(raw) or sum(raw)&65535!=crc or 44*count>size:
        raise WakeError('资源目录校验失败。')
    out=[]
    tail=44*count
    for pos in range(0,tail,44):
        name,length,offset,w,h=struct.unpack_from('<32sIIHH',raw,pos)
        name=name.split(b'\0',1)[0].decode('ascii')
        at=tail+offset
        if not name or at+2+length>size or raw[at:at+2]!=b'ZZ':
            raise WakeError('资源文件条目无效。')
        out.append((name,w,h,raw[at+2:at+2+length]))
    if len({r[0] for r in out})!=len(out):raise WakeError('资源文件重名。')
    return out

def asset_pack(rows):
    data=bytearray(); table=bytearray()
    for name,w,h,entry in rows:
        table+=struct.pack('<32sIIHH',name.encode('ascii'),len(entry),len(data),w,h)
        data+=b'ZZ'+entry
    payload=table+data
    return struct.pack('<III',len(rows),sum(payload)&65535,len(payload))+payload

def models_read(data):
    count,=struct.unpack_from('<I',data); pos=4; out=[]
    if not 1<=count<=32: raise WakeError('语音模型目录无效。')
    for _ in range(count):
        key,n=struct.unpack_from('<32sI',data,pos); pos+=36
        if not 1<=n<=64: raise WakeError('语音模型文件数量无效。')
        fs=[]
        for _ in range(n):
            name,offset,length=struct.unpack_from('<32sII',data,pos); pos+=40
            if offset+length>len(data): raise WakeError('语音模型文件不完整。')
            fs.append((name.split(b'\0',1)[0].decode('ascii'),data[offset:offset+length]))
        out.append((key.split(b'\0',1)[0].decode('ascii'),fs))
    return out

def models_pack(models):
    offset=4+36*len(models)+40*sum(len(fs) for _,fs in models)
    heads=bytearray(struct.pack('<I',len(models))); body=bytearray()
    for key,fs in models:
        heads+=struct.pack('<32sI',key.encode(),len(fs))
        for name,data in fs:
            heads+=struct.pack('<32sII',name.encode(),offset+len(body),len(data))
            body+=data
    return heads+body

def make(words,source=SOURCE):
    original=(source/'base-assets.bin').read_bytes()
    entries=asset_read(original)
    index=json.loads(next(data for name,_,_,data in entries if name=='index.json'))
    filename=index.get('srmodels')
    models=models_read(next(data for name,_,_,data in entries if name==filename))
    if not any(k.startswith('wn') for k,_ in models): raise WakeError('基础唤醒模型未找到。')
    mn='mn5q8_cn'
    if any(k==mn for k,_ in models): raise WakeError('基础资源已有同名模型。')
    models.append((mn,[(n,(source/mn/n).read_bytes()) for n in ('_MODEL_INFO_','mn5q8_data','mn5q8_index')]))
    commands=[{'command':x['pinyin'],'text':x['label'],'action':'wake'} for x in [BASE]+words]
    index['multinet_model']={'language':'cn','duration':3000,'threshold':0.2,'commands':commands}
    replacements={filename:models_pack(models),'index.json':json.dumps(index,ensure_ascii=False,separators=(',',':')).encode()}
    result=asset_pack([(n,w,h,replacements.get(n,d)) for n,w,h,d in entries])
    if len(result)>MAX_SIZE: raise WakeError('资源包超过设备的资源分区容量。')
    return result

def saved():
    f=ROOT/'admin-settings.json'
    if not f.exists():return {"words":[],"queued":None}
    data=json.loads(f.read_text(encoding='utf-8'))
    return {"words":[clean(x['label'],x['pinyin']) for x in data.get('words',[])],
            "queued":data.get('queued')}

def persist(data):
    ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    f=ROOT/('settings-'+secrets.token_hex(8)+'.tmp')
    fd=os.open(f,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as w:json.dump(data,w,ensure_ascii=False)
    f.replace(ROOT/'admin-settings.json')

def package(content):
    PACKS.mkdir(mode=0o700,parents=True,exist_ok=True)
    now=time.time()
    for f in PACKS.iterdir():
        if re.fullmatch(r'[0-9a-f]{48}\.bin',f.name) and now-f.stat().st_mtime>TTL:
            f.unlink()
    if len(list(PACKS.glob('*.bin')))>=12:raise WakeError('待下发包已达上限，请等旧链接过期。')
    key=secrets.token_hex(24)
    f=PACKS/(key+'.bin')
    fd=os.open(f,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'wb') as w:w.write(content)
    return key

async def download(req):
    key=req.match_info['key']
    if not re.fullmatch(r'[0-9a-f]{48}',key): raise web.HTTPNotFound()
    f=PACKS/(key+'.bin')
    if not f.is_file() or time.time()-f.stat().st_mtime>TTL: raise web.HTTPNotFound()
    return web.FileResponse(f,headers={'Cache-Control':'no-store','Content-Type':'application/octet-stream',
        'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'})

async def send_fixed_asset(conn,key):
    client=getattr(conn,'mcp_client',None)
    if not client or not getattr(conn,'features',{}).get('mcp') or not await client.is_ready():
        raise WakeError('设备未准备好接收资源。可先用原唤醒词唤醒，再重试。')
    base_origin=configured_asset_origin()
    ident=await client.get_next_id()
    future=asyncio.get_running_loop().create_future()
    await client.register_call_result_future(ident,future)
    # Fixed, locally generated URL only. Avoid the generic MCP logger logging the URL.
    frame={'type':'mcp','payload':{'jsonrpc':'2.0','id':ident,'method':'tools/call',
      'params':{'name':'self.assets.set_download_url','arguments':{'url':base_origin+'/xj-wake-assets/'+key}}}}
    try:
        await conn.websocket.send(json.dumps(frame,separators=(',',':')))
        result=await asyncio.wait_for(future,8)
    except (TimeoutError,OSError,RuntimeError) as e:
        raise WakeError('设备没有确认，未标记为已下发。') from e
    finally:
        await client.cleanup_call_result(ident)
    if not isinstance(result,dict) or result.get('isError') or not any(
        isinstance(row,dict) and row.get('type')=='text' and str(row.get('text','')).strip().lower()=='true'
        for row in (result.get('content') or [])):
        raise WakeError('设备未确认接收唤醒资源。')

lock=None
async def control(d,live):
    global lock
    if lock is None: lock=asyncio.Lock()
    async with lock:
        data=saved()
        op=d['op']
        if op=='wake_add':
            x=clean(d.get('label'),d.get('pinyin'))
            if len(data['words'])>=MAX_WORDS:raise WakeError('最多添加 5 个词，原唤醒词不计入。')
            if any(x['label']==a['label'] or x['pinyin']==a['pinyin'] for a in data['words']+[BASE]):
                raise WakeError('这个唤醒词或拼音已经存在。')
            data['words'].append(x)
            persist(data)
        elif op=='wake_remove':
            data['words']=[a for a in data['words'] if a['label']!=d.get('label')]
            persist(data)
        elif op in ('wake_send','wake_restore'):
            configured_asset_origin()
            ident=d.get('device')
            if not isinstance(ident,str):raise WakeError('请选择在线设备。')
            conn=live.get(ident)
            if conn is None or conn.stop_event.is_set():raise WakeError('设备不在线，请先唤醒。')
            if op=='wake_send' and not data['words']:raise WakeError('请先添加至少一个新词。')
            if op=='wake_restore': blob=await asyncio.to_thread((SOURCE/'base-assets.bin').read_bytes)
            else: blob=await asyncio.to_thread(make,data['words'])
            key=await asyncio.to_thread(package,blob)
            await send_fixed_asset(conn,key)
            data['queued']={'at':int(time.time()*1000),'restore':op=='wake_restore'}
            persist(data)
        return {'base':BASE,**data}
