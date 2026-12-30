"""Single-process NFC control plane. Enabled explicitly on the Hangzhou deployment."""
import asyncio, json, os, re, sqlite3, time, uuid, weakref
from pathlib import Path
from aiohttp import web
from core.chat_history import history
from core import wakewords

enabled = os.getenv("XJ_ADMIN") == "1"
voices = {
    "zh_female_vv_uranus_bigtts": "Vivi 2.0",
    "zh_female_xiaohe_uranus_bigtts": "小何 2.0",
    "zh_male_m191_uranus_bigtts": "云舟 2.0",
    "zh_male_taocheng_uranus_bigtts": "小天 2.0",
    "zh_female_yingyujiaoxue_uranus_bigtts": "Tina老师 2.0",
    "multi_female_yingyujiaoxue_v3_uranus_bigtts": "Tina老师 3.0",
    "zh_male_shaonianzixin_uranus_bigtts": "少年梓辛 2.0",
    "zh_male_kailangdidi_uranus_bigtts": "开朗弟弟 2.0",
    "zh_male_naiqimengwa_uranus_bigtts": "奶气萌娃 2.0",
    "zh_female_cancan_uranus_bigtts": "知性灿灿 2.0",
    "multi_female_wenroushunv_v3_uranus_bigtts": "温柔淑女 3.0",
    "multi_female_xiaoxue_v3_uranus_bigtts": "儿童绘本 3.0",
    "zh_female_sophie_uranus_bigtts": "魅力苏菲 2.0",
    "zh_female_qingxinnvsheng_uranus_bigtts": "清新女声 2.0",
    "zh_female_wenroumama_uranus_bigtts": "温柔妈妈 2.0",
    "zh_male_linjiananhai_uranus_bigtts": "邻家男孩 2.0",
    "zh_female_yingtaowanzi_uranus_bigtts": "樱桃丸子 2.0",
    "zh_male_xionger_uranus_bigtts": "熊二 2.0",
    "multi_female_zhixingnv_v3_uranus_bigtts": "知性女声 3.0",
    "multi_female_xinlingjitang_v3_uranus_bigtts": "心灵鸡汤 3.0",
    "multi_female_wenrouxiaoya_v3_uranus_bigtts": "温柔小雅 3.0",
    "multi_male_yangguangqingnian_v3_uranus_bigtts": "阳光青年 3.0",
}
live = weakref.WeakValueDictionary()
locks = weakref.WeakKeyDictionary()
db = None

def init(conf, path="data/console.db"):
    global db
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
    PRAGMA foreign_keys=ON;
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS roles(id TEXT PRIMARY KEY,name TEXT UNIQUE,prompt TEXT,style TEXT,voice TEXT,speed INTEGER);
    CREATE TABLE IF NOT EXISTS cards(uid TEXT PRIMARY KEY,label TEXT,role TEXT REFERENCES roles(id),seen INTEGER);
    CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY,role TEXT REFERENCES roles(id),seen INTEGER);
    """)
    with db:
        for key, item in conf["persona"]["presets"].items():
            db.execute("INSERT OR IGNORE INTO roles VALUES(?,?,?,?,?,?)",
                (key,item["name"],item["prompt"],"",conf["doubao_realtime"]["voice"],0))
    assert role("xiaojian")
    if enabled: history.start()

def role(key):
    return db.execute("SELECT * FROM roles WHERE id=?",(key,)).fetchone()

def uid(value):
    value=re.sub("[: -]","",str(value)).upper()
    if not re.fullmatch("(?:[0-9A-F]{8}|[0-9A-F]{14}|[0-9A-F]{20})",value):
        raise ValueError("UID 需为 8、14 或 20 位十六进制字符")
    return value

def apply(c,r):
    c.apply_persona(r["id"],dict(name=r["name"],prompt=r["prompt"]+"\n"+r["style"]))
    c.xj_audio=(r["voice"],r["speed"])

def hello(c):
    if not enabled:return
    live[c.device_id]=c
    c.welcome_msg["dynamic_cards"]=True
    with db:
        db.execute("INSERT INTO devices VALUES(?,'xiaojian',?) ON CONFLICT(id) DO UPDATE SET seen=excluded.seen",
                   (c.device_id,int(time.time())))
    apply(c,role(db.execute("SELECT role FROM devices WHERE id=?",(c.device_id,)).fetchone()[0]))

async def change(c,key):
    r=role(key)
    if not r:raise ValueError("找不到该人格")
    rt=c.doubao_realtime
    if rt:
        await rt.interrupt()
        await rt.close()
    apply(c,r)
    with db:
        db.execute("UPDATE devices SET role=?,seen=? WHERE id=?",(key,int(time.time()),c.device_id))
    return dict(status="success",name=r["name"],current_preset_id=key,applied="next_turn")

async def scan(c,value):
    try:
        u=uid(value)
    except ValueError:
        return dict(status="error",code="invalid_uid")
    with db:
        db.execute("INSERT INTO cards VALUES(?,'',NULL,?) ON CONFLICT(uid) DO UPDATE SET seen=excluded.seen",
                   (u,int(time.time()*1000)))
        key=db.execute("SELECT role FROM cards WHERE uid=?",(u,)).fetchone()[0]
    if not key:return dict(status="error",code="unbound")
    async with locks.setdefault(c,asyncio.Lock()):
        return await change(c,"xiaojian" if c.persona_id==key else key)

def state():
    out={"voices":voices}
    for table,order in (("roles","rowid"),("cards","seen DESC"),("devices","seen DESC")):
        out[table]=[dict(r) for r in db.execute(f"SELECT * FROM {table} ORDER BY {order}")]
    for device in out["devices"]:
        c=live.get(device["id"])
        device["online"]=bool(c and not c.stop_event.is_set())
    return web.json_response(out)

async def api(req):
    if req.method=="GET":return state()
    if req.headers.get("X-XJ")!="1" or req.content_type!="application/json":
        raise web.HTTPForbidden()
    try:
        d=await req.json()
        def field(k,n,required=True):
            v=d.get(k,"")
            if not isinstance(v,str) or len(v)>n or (required and not v.strip()):
                raise ValueError("字段为空或过长")
            return v.strip()
        op=d["op"]
        if op in ("wake_get","wake_add","wake_remove","wake_send","wake_restore"):
            try:
                return web.json_response(await wakewords.control(d,live),headers={"Cache-Control":"no-store"})
            except (wakewords.WakeError,ValueError) as e:
                return web.json_response({"error":str(e)},status=400,headers={"Cache-Control":"no-store"})
            except (OSError,RuntimeError):
                return web.json_response({"error":"唤醒词服务暂不可用或设备未确认"},status=503,headers={"Cache-Control":"no-store"})
        if op=="history":
            try:
                result=history.page(d.get("before"))
            except (sqlite3.Error,OSError):
                return web.json_response({"error":"对话历史暂时不可用"},status=503,headers={"Cache-Control":"no-store"})
            except ValueError:
                return web.json_response({"error":"分页参数无效"},status=400,headers={"Cache-Control":"no-store"})
            return web.json_response(result,headers={"Cache-Control":"no-store"})
        if op=="card":
            u=uid(d["uid"])
            key=d.get("role") or None
            if key and not role(key):raise ValueError("请选择有效人格")
            with db:
                if not d.get("edit") and db.execute("SELECT 1 FROM cards WHERE uid=?",(u,)).fetchone():
                    raise ValueError("此卡已登记，请在列表中编辑")
                db.execute("INSERT INTO cards VALUES(?,?,?,0) ON CONFLICT(uid) DO UPDATE SET label=excluded.label,role=excluded.role",
                            (u,field("label",32,False),key))
        elif op=="role":
            key=field("id",48,False) or uuid.uuid4().hex
            if d.get("id") and not role(key):raise ValueError("人格不存在")
            speed=int(d["speed"])
            if not -50<=speed<=100 or d["voice"] not in voices:raise ValueError("音色或语速无效")
            with db:
                db.execute("""INSERT INTO roles VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                  name=excluded.name,prompt=excluded.prompt,style=excluded.style,voice=excluded.voice,speed=excluded.speed""",
                  (key,field("name",20),field("prompt",3500),field("style",250,False),d["voice"],speed))
            for c in list(live.values()):
                if c.persona_id==key:apply(c,role(key))
        elif op=="switch":
            key=field("role",48)
            device=field("device",80)
            if not role(key):raise ValueError("人格不存在")
            c=live.get(device)
            if c and not c.stop_event.is_set():
                async with locks.setdefault(c,asyncio.Lock()):
                    ack=await change(c,key)
                    await c.websocket.send(json.dumps(dict(type="persona",dynamic=True,**ack)))
            else:
                with db:
                    if not db.execute("UPDATE devices SET role=? WHERE id=?",(key,device)).rowcount:
                        raise ValueError("设备不存在")
        else:raise ValueError("不支持的操作")
        return state()
    except (TypeError,KeyError,ValueError,sqlite3.IntegrityError) as e:
        return web.json_response({"error":str(e) if isinstance(e,ValueError) else "请检查字段或重名"},status=400)

async def start(conf):
    init(conf)
    bind=os.getenv("XJ_BIND","127.0.0.1")
    @web.middleware
    async def protect(req,handler):
        if bind=="127.0.0.1":
            if req.host not in {"127.0.0.1:18098","localhost:18098"}:
                raise web.HTTPForbidden()
            if req.method=="POST" and req.headers.get("Origin") not in (None,"http://"+req.host):
                raise web.HTTPForbidden()
        return await handler(req)
    app=web.Application(client_max_size=32768,middlewares=[protect])
    async def page(req):
        return web.FileResponse(Path(__file__).with_name("console.html"))
    app.router.add_get("/admin/",page)
    app.router.add_get("/admin/api",api)
    app.router.add_get("/xj-wake-assets/{key}",wakewords.download)
    app.router.add_post("/admin/api",api)
    runner=web.AppRunner(app,access_log=None)
    await runner.setup()
    await web.TCPSite(runner,bind,8099).start()
