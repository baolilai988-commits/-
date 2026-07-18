import io, csv, shutil, requests
from functools import wraps
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash, session, send_file
from waitress import serve
from openpyxl import Workbook
from config import WEB_HOST, WEB_PORT, WEB_USERNAME, WEB_PASSWORD, FLASK_SECRET, DB_FILE, BACKUP_DIR
from database import init_db, db, get_setting, set_setting, audit, now_text
from common import build_channels

app=Flask(__name__)
app.secret_key=FLASK_SECRET

def login_required(fn):
    @wraps(fn)
    def wrapper(*a,**kw):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return fn(*a,**kw)
    return wrapper

@app.route("/login",methods=["GET","POST"])
def login():
    if request.method=="POST":
        if request.form.get("username")==WEB_USERNAME and request.form.get("password")==WEB_PASSWORD:
            session["logged_in"]=True
            audit(WEB_USERNAME,"login")
            return redirect(url_for("dashboard"))
        flash("账号或密码错误。")
    return render_template("login.html")

@app.get("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.get("/")
@login_required
def dashboard():
    with db() as conn:
        stats={
            "pcount":conn.execute("SELECT COUNT(*) c FROM products").fetchone()["c"],
            "ccount":conn.execute("SELECT COUNT(*) c FROM categories").fetchone()["c"],
            "gcount":conn.execute("SELECT COUNT(*) c FROM bot_groups").fetchone()["c"],
            "lcount":conn.execute("SELECT COUNT(*) c FROM ledger WHERE is_deleted=0").fetchone()["c"],
        }
    return render_template("dashboard.html",**stats)

@app.route("/products")
@login_required
def products():
    with db() as conn:
        cats=conn.execute("SELECT * FROM categories ORDER BY sort_order,id").fetchall()
        rows=conn.execute("""SELECT p.*,c.name category_name FROM products p LEFT JOIN categories c ON c.id=p.category_id ORDER BY c.sort_order,p.sort_order,p.id""").fetchall()
    return render_template("products.html",categories=cats,products=rows,global_profit=float(get_setting("global_profit","0.2")))

@app.post("/category/add")
@login_required
def category_add():
    with db() as conn:
        conn.execute("INSERT INTO categories(name,emoji,sort_order,enabled) VALUES(?,?,?,1)",(
            request.form["name"].strip(),request.form.get("emoji","📦").strip() or "📦",int(request.form.get("sort_order",0) or 0)))
        conn.commit()
    audit(WEB_USERNAME,"category_add",request.form["name"])
    return redirect(url_for("products"))

@app.post("/product/add")
@login_required
def product_add():
    f=request.form; profit=f.get("profit","").strip()
    with db() as conn:
        conn.execute("""INSERT INTO products(category_id,name,payment_type,amount_range,upstream_rate,profit,description,sort_order,enabled,updated_at) VALUES(?,?,?,?,?,?,?,?,1,?)""",(
            int(f["category_id"]) if f.get("category_id") else None,f["name"].strip(),f.get("payment_type","").strip(),f.get("amount_range","").strip(),float(f["upstream_rate"]),float(profit) if profit else None,f.get("description","").strip(),int(f.get("sort_order",0) or 0),now_text()))
        conn.commit()
    audit(WEB_USERNAME,"product_add",f["name"])
    return redirect(url_for("products"))

@app.post("/product/<int:pid>/toggle")
@login_required
def product_toggle(pid):
    with db() as conn:
        conn.execute("UPDATE products SET enabled=CASE enabled WHEN 1 THEN 0 ELSE 1 END WHERE id=?",(pid,));conn.commit()
    audit(WEB_USERNAME,"product_toggle",str(pid))
    return redirect(url_for("products"))

@app.post("/product/<int:pid>/delete")
@login_required
def product_delete(pid):
    with db() as conn:
        conn.execute("DELETE FROM products WHERE id=?",(pid,));conn.commit()
    audit(WEB_USERNAME,"product_delete",str(pid))
    return redirect(url_for("products"))

@app.route("/finance")
@login_required
def finance():
    q=request.args.get("q","").strip()
    with db() as conn:
        if q:
            rows=conn.execute("""SELECT * FROM ledger WHERE is_deleted=0 AND (chat_title LIKE ? OR operator_username LIKE ? OR CAST(id AS TEXT)=?) ORDER BY id DESC LIMIT 500""",(f"%{q}%",f"%{q}%",q.lstrip("#"))).fetchall()
        else:
            rows=conn.execute("SELECT * FROM ledger WHERE is_deleted=0 ORDER BY id DESC LIMIT 500").fetchall()
    return render_template("finance.html",records=rows,q=q)

@app.post("/finance/<int:rid>/delete")
@login_required
def finance_delete(rid):
    with db() as conn:
        conn.execute("UPDATE ledger SET is_deleted=1 WHERE id=?",(rid,));conn.commit()
    audit(WEB_USERNAME,"ledger_revoke",str(rid))
    return redirect(url_for("finance"))

@app.route("/groups")
@login_required
def groups():
    with db() as conn:
        rows=conn.execute("SELECT * FROM bot_groups ORDER BY updated_at DESC").fetchall()
    return render_template("groups.html",groups=rows)

@app.route("/push",methods=["GET","POST"])
@login_required
def push():
    from config import CHANNEL_BOT_TOKEN
    with db() as conn:
        groups=conn.execute("SELECT * FROM bot_groups WHERE bot_type='channel' AND enabled=1 ORDER BY title").fetchall()
    preview=build_channels()
    if request.method=="POST":
        target=request.form.get("target","all")
        mode=request.form.get("mode","channels")
        custom=request.form.get("custom_text","").strip()
        confirm=request.form.get("confirm","")
        if confirm!="确认推送":
            flash("请输入“确认推送”后再发送。")
            return redirect(url_for("push"))
        selected=groups if target=="all" else [g for g in groups if str(g["chat_id"])==target]
        content=preview if mode=="channels" else custom
        if not content:
            flash("推送内容不能为空。"); return redirect(url_for("push"))
        okc=failc=0
        for g in selected:
            payload={"chat_id":g["chat_id"],"text":content}
            if mode=="channels": payload["parse_mode"]="HTML"
            try:
                r=requests.post(f"https://api.telegram.org/bot{CHANNEL_BOT_TOKEN}/sendMessage",data=payload,timeout=15)
                if r.ok: okc+=1
                else: failc+=1
            except Exception:
                failc+=1
        with db() as conn:
            conn.execute("""INSERT INTO push_logs(target,content_type,success_count,failed_count,created_at) VALUES(?,?,?,?,?)""",
                         (target,mode,okc,failc,now_text()))
            conn.commit()
        audit(WEB_USERNAME,"push",target,f"成功{okc} 失败{failc}")
        flash(f"推送完成：成功 {okc}，失败 {failc}")
        return redirect(url_for("push"))
    with db() as conn:
        logs=conn.execute("SELECT * FROM push_logs ORDER BY id DESC LIMIT 100").fetchall()
    return render_template("push.html",groups=groups,preview=preview,logs=logs)

@app.route("/group/<int:chat_id>/settings",methods=["GET","POST"])
@login_required
def group_settings(chat_id):
    with db() as conn:
        row=conn.execute("SELECT * FROM group_settings WHERE chat_id=?",(chat_id,)).fetchone()
        group=conn.execute("SELECT * FROM bot_groups WHERE chat_id=?",(chat_id,)).fetchone()
        if not row:
            conn.execute("""INSERT INTO group_settings(chat_id,allow_negative,duplicate_seconds,large_debit_threshold,updated_at)
                            VALUES(?,0,15,5000,?)""",(chat_id,now_text()))
            conn.commit()
            row=conn.execute("SELECT * FROM group_settings WHERE chat_id=?",(chat_id,)).fetchone()
    if request.method=="POST":
        with db() as conn:
            conn.execute("""UPDATE group_settings SET allow_negative=?,duplicate_seconds=?,large_debit_threshold=?,updated_at=? WHERE chat_id=?""",
                         (1 if request.form.get("allow_negative") else 0,
                          int(request.form.get("duplicate_seconds",15) or 15),
                          float(request.form.get("large_debit_threshold",5000) or 5000),
                          now_text(),chat_id))
            conn.commit()
        audit(WEB_USERNAME,"group_settings",str(chat_id))
        flash("群设置已保存。")
        return redirect(url_for("groups"))
    return render_template("group_settings.html",row=row,group=group)

@app.route("/settings",methods=["GET","POST"])
@login_required
def settings():
    if request.method=="POST":
        for key in ["channel_title","global_profit","daily_report_chat_id","daily_report_time"]:
            set_setting(key,request.form.get(key,"").strip())
        set_setting("show_updated_at","1" if request.form.get("show_updated_at") else "0")
        set_setting("daily_report_enabled","1" if request.form.get("daily_report_enabled") else "0")
        audit(WEB_USERNAME,"settings_update")
        flash("设置已保存。")
        return redirect(url_for("settings"))
    return render_template("settings.html",
        channel_title=get_setting("channel_title"),
        global_profit=get_setting("global_profit"),
        show_updated_at=get_setting("show_updated_at")=="1",
        daily_report_enabled=get_setting("daily_report_enabled")=="1",
        daily_report_chat_id=get_setting("daily_report_chat_id"),
        daily_report_time=get_setting("daily_report_time"))

@app.get("/audit")
@login_required
def audit_page():
    with db() as conn:
        rows=conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 500").fetchall()
    return render_template("audit.html",logs=rows)

@app.get("/backup")
@login_required
def backup():
    BACKUP_DIR.mkdir(parents=True,exist_ok=True)
    dest=BACKUP_DIR/f"baolilai_{datetime.now():%Y%m%d_%H%M%S}.db"
    shutil.copy2(DB_FILE,dest)
    audit(WEB_USERNAME,"backup",dest.name)
    return send_file(dest,as_attachment=True)

@app.get("/export.xlsx")
@login_required
def export_xlsx():
    wb=Workbook(); ws=wb.active; ws.title="财务账单"
    ws.append(["编号","群组","类型","人民币","汇率","U数量","操作人","Telegram ID","时间"])
    with db() as conn:
        rows=conn.execute("SELECT * FROM ledger WHERE is_deleted=0 ORDER BY id").fetchall()
    for r in rows:
        who=f"@{r['operator_username']}" if r["operator_username"] else r["operator_name"]
        ws.append([r["id"],r["chat_title"],"入款" if r["entry_type"]=="credit" else "下发",r["fiat_amount"],r["rate"],r["usdt_amount"],who,r["operator_id"],r["created_at"]])
    bio=io.BytesIO();wb.save(bio);bio.seek(0)
    return send_file(bio,as_attachment=True,download_name="保利来财务账单.xlsx")

if __name__=="__main__":
    init_db()
    print(f"网页后台独立运行：http://{WEB_HOST}:{WEB_PORT}")
    serve(app,host=WEB_HOST,port=WEB_PORT)