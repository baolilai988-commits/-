import re
import json
import logging
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters
from config import FINANCE_BOT_TOKEN, ADMIN_IDS
from database import init_db, db, now_text
from common import ensure_group, user_display, fmt, today_range, ledger_totals

logging.basicConfig(level=logging.INFO)


def get_group_settings(chat_id):
    with db() as conn:
        row = conn.execute("SELECT * FROM group_settings WHERE chat_id=?", (chat_id,)).fetchone()
        if not row:
            conn.execute("""
                INSERT INTO group_settings(chat_id,allow_negative,duplicate_seconds,large_debit_threshold,updated_at)
                VALUES(?,0,15,5000,?)
            """, (chat_id, now_text()))
            conn.commit()
            row = conn.execute("SELECT * FROM group_settings WHERE chat_id=?", (chat_id,)).fetchone()
    return row

def current_balance(chat_id):
    t = ledger_totals(chat_id)
    return Decimal(str(t["credit"])) - Decimal(str(t["debit"]))

def duplicate_entry(chat_id, entry_type, fiat, rate, usdt, operator_id, seconds):
    with db() as conn:
        row = conn.execute("""
            SELECT id,created_at FROM ledger
            WHERE chat_id=? AND entry_type=? AND is_deleted=0
              AND COALESCE(fiat_amount,-1)=COALESCE(?, -1)
              AND COALESCE(rate,-1)=COALESCE(?, -1)
              AND usdt_amount=?
              AND operator_id=?
              AND created_at >= datetime('now', ?)
            ORDER BY id DESC LIMIT 1
        """, (
            chat_id, entry_type,
            float(fiat) if fiat is not None else None,
            float(rate) if rate is not None else None,
            float(usdt), operator_id, f"-{int(seconds)} seconds"
        )).fetchone()
    return row

def add_entry(update, entry_type, usdt, fiat=None, rate=None, note=""):
    chat,user = update.effective_chat,update.effective_user
    raw = update.effective_message.text.strip()
    if note:
        raw += f" | 备注:{note}"
    with db() as conn:
        cur=conn.execute("""
            INSERT INTO ledger(
              chat_id,chat_title,entry_type,fiat_amount,rate,usdt_amount,
              raw_text,operator_id,operator_username,operator_name,created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
        """,(
            chat.id,chat.title or chat.full_name or "未命名",entry_type,
            float(fiat) if fiat is not None else None,
            float(rate) if rate is not None else None,
            float(usdt),raw,
            user.id if user else None,
            user.username if user and user.username else "",
            " ".join(x for x in [getattr(user,"first_name",""),getattr(user,"last_name","")] if x).strip(),
            now_text()
        ))
        conn.commit()
        return cur.lastrowid

def summary(chat_id):
    start,end=today_range()
    t=ledger_totals(chat_id,start,end)
    return (
        "📊 今日账务\n\n"
        f"💵 入款人民币：{fmt(t['fiat'])}\n"
        f"💰 入款折合：{fmt(t['credit'])} U\n"
        f"📤 已下发：{fmt(t['debit'])} U\n"
        f"📌 今日结余：{fmt(Decimal(str(t['credit']))-Decimal(str(t['debit'])))} U\n\n"
        f"入款：{t['credit_count'] or 0} 笔\n"
        f"下发：{t['debit_count'] or 0} 笔\n"
        f"合计：{t['total_count'] or 0} 笔"
    )

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await context.bot.send_message(update.effective_chat.id,
        "财务机器人已启动。\n\n开始：开始\n关闭：关闭\n入款：+10000/8.9\n下发：下发1300\n查询：查账 / 明细")

async def id_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await context.bot.send_message(update.effective_chat.id,
        f"你的用户ID：{update.effective_user.id}\n当前聊天ID：{update.effective_chat.id}")

async def text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg=update.effective_message
    if not msg or not msg.text:return
    text=msg.text.strip()
    chat=update.effective_chat
    ensure_group(chat.id,chat.title or chat.full_name or "未命名","finance")
    with db() as conn:
        group=conn.execute("SELECT * FROM bot_groups WHERE chat_id=?",(chat.id,)).fetchone()

    if text in {"开始","开始记账"}:
        with db() as conn:
            conn.execute("UPDATE bot_groups SET bookkeeping_enabled=1,updated_at=? WHERE chat_id=?",(now_text(),chat.id))
            conn.commit()
        await context.bot.send_message(chat.id,"✅ 已开始记账")
        return

    if text in {"关闭","关闭记账"}:
        with db() as conn:
            conn.execute("UPDATE bot_groups SET bookkeeping_enabled=0,updated_at=? WHERE chat_id=?",(now_text(),chat.id))
            conn.commit()
        await context.bot.send_message(chat.id,"⏸ 已关闭记账")
        return

    if text.lower()=="z0":
        await context.bot.send_message(chat.id,
            f"📊 当前状态\n\n记账：{'开启' if group and group['bookkeeping_enabled'] else '关闭'}\n入款：+金额/汇率\n下发：下发U数量")
        return

    if not group or not group["bookkeeping_enabled"]:
        return

    m=re.fullmatch(r"\+\s*([0-9,]+(?:\.[0-9]+)?)\s*/\s*([0-9]+(?:\.[0-9]+)?)(?:\s+(.+))?",text)
    if m:
        fiat=Decimal(m.group(1).replace(",","")); rate=Decimal(m.group(2))
        note=(m.group(3) or "").strip()
        if rate <= 0:
            await context.bot.send_message(chat.id,"汇率必须大于0。"); return
        usdt=(fiat/rate).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
        gs=get_group_settings(chat.id)
        dup=duplicate_entry(chat.id,"credit",fiat,rate,usdt,update.effective_user.id,gs["duplicate_seconds"])
        if dup:
            await context.bot.send_message(chat.id,
                f"⚠ 疑似重复记账\n\n相同账目 #{dup['id']:04d} 刚刚已经记录。\n如确实需要重复入账，请等待 {gs['duplicate_seconds']} 秒后再发送。")
            return
        rid=add_entry(update,"credit",usdt,fiat,rate,note)
        all_t=ledger_totals(chat.id)
        start,end=today_range(); day=ledger_totals(chat.id,start,end)
        balance=Decimal(str(all_t["credit"]))-Decimal(str(all_t["debit"]))
        await context.bot.send_message(chat.id,
            "✅ 入款已记录\n\n"
            f"账单编号：#{rid:04d}\n"
            f"入款金额：{fmt(fiat)}\n"
            f"使用汇率：{rate}\n"
            f"折合数量：{fmt(usdt)} U\n" + (f"备注：{note}\n" if note else "") + "\n"
            f"记账人：{user_display(update.effective_user)}\n"
            f"记账时间：{datetime.now():%Y-%m-%d %H:%M:%S}\n\n"
            "────────────\n"
            f"今日入款：{fmt(day['credit'])} U（{day['credit_count'] or 0}笔）\n"
            f"今日下发：{fmt(day['debit'])} U（{day['debit_count'] or 0}笔）\n"
            f"今日结余：{fmt(Decimal(str(day['credit']))-Decimal(str(day['debit'])))} U\n\n"
            f"📌 总账余额：{fmt(balance)} U")
        return

    m=re.fullmatch(r"下发\s*([0-9,]+(?:\.[0-9]+)?)\s*[uU]?(?:\s+(.+))?",text)
    if m:
        usdt=Decimal(m.group(1).replace(",","")).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
        note=(m.group(2) or "").strip()
        gs=get_group_settings(chat.id)
        bal=current_balance(chat.id)
        if not gs["allow_negative"] and usdt > bal:
            await context.bot.send_message(chat.id,
                "⚠ 余额不足，已阻止下发\n\n"
                f"当前余额：{fmt(bal)} U\n"
                f"本次下发：{fmt(usdt)} U\n"
                f"差额：{fmt(usdt-bal)} U\n\n"
                "可由管理员在后台开启“允许负余额”。")
            return
        dup=duplicate_entry(chat.id,"debit",None,None,usdt,update.effective_user.id,gs["duplicate_seconds"])
        if dup:
            await context.bot.send_message(chat.id,
                f"⚠ 疑似重复下发\n\n相同账目 #{dup['id']:04d} 刚刚已经记录。")
            return
        rid=add_entry(update,"debit",usdt,note=note)
        all_t=ledger_totals(chat.id)
        start,end=today_range(); day=ledger_totals(chat.id,start,end)
        balance=Decimal(str(all_t["credit"]))-Decimal(str(all_t["debit"]))
        await context.bot.send_message(chat.id,
            "✅ 下发已记录\n\n"
            f"账单编号：#{rid:04d}\n"
            f"下发数量：{fmt(usdt)} U\n" + (f"备注：{note}\n" if note else "") + "\n"
            f"下发人：{user_display(update.effective_user)}\n"
            f"下发时间：{datetime.now():%Y-%m-%d %H:%M:%S}\n\n"
            "────────────\n"
            f"今日入款：{fmt(day['credit'])} U（{day['credit_count'] or 0}笔）\n"
            f"今日下发：{fmt(day['debit'])} U（{day['debit_count'] or 0}笔）\n"
            f"今日结余：{fmt(Decimal(str(day['credit']))-Decimal(str(day['debit'])))} U\n\n"
            f"📌 总账余额：{fmt(balance)} U")
        return

    if text in {"查账","今日","今日账单"}:
        await context.bot.send_message(chat.id,summary(chat.id))
        return

    if text=="明细":
        with db() as conn:
            rows=conn.execute("""SELECT * FROM ledger WHERE chat_id=? AND is_deleted=0 ORDER BY id DESC LIMIT 20""",(chat.id,)).fetchall()
        if not rows:
            await context.bot.send_message(chat.id,"暂无账务记录。");return
        lines=["🧾 最近20笔账单明细",""]
        for r in reversed(rows):
            who=f"@{r['operator_username']}" if r["operator_username"] else (r["operator_name"] or str(r["operator_id"]))
            if r["entry_type"]=="credit":
                lines.append(f"#{r['id']:04d} 入款\n{fmt(r['fiat_amount'])}/{r['rate']} = {fmt(r['usdt_amount'])} U\n操作人：{who}\n时间：{r['created_at']}")
            else:
                lines.append(f"#{r['id']:04d} 下发\n{fmt(r['usdt_amount'])} U\n操作人：{who}\n时间：{r['created_at']}")
        await context.bot.send_message(chat.id,"\n\n".join(lines))
        return

    if text=="撤销":
        if ADMIN_IDS and update.effective_user.id not in ADMIN_IDS:
            await context.bot.send_message(chat.id,"你没有撤销权限。");return
        with db() as conn:
            row=conn.execute("SELECT id FROM ledger WHERE chat_id=? AND is_deleted=0 ORDER BY id DESC LIMIT 1",(chat.id,)).fetchone()
            if not row:
                await context.bot.send_message(chat.id,"暂无可撤销记录。");return
            full=conn.execute("SELECT * FROM ledger WHERE id=?",(row["id"],)).fetchone()
            conn.execute("UPDATE ledger SET is_deleted=1 WHERE id=?",(row["id"],))
            conn.execute("""
                INSERT INTO ledger_revisions(
                    ledger_id,action,old_data,new_data,operator_id,operator_name,reason,created_at
                ) VALUES(?,?,?,?,?,?,?,?)
            """,(
                row["id"],"revoke",json.dumps(dict(full),ensure_ascii=False),"",
                update.effective_user.id,user_display(update.effective_user),"Telegram撤销",now_text()
            ))
            conn.commit()
        await context.bot.send_message(chat.id,f"✅ 已撤销 #{row['id']:04d}\n\n{summary(chat.id)}")

if __name__=="__main__":
    init_db()
    if not FINANCE_BOT_TOKEN: raise RuntimeError("请填写 FINANCE_BOT_TOKEN")
    app=ApplicationBuilder().token(FINANCE_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start",start))
    app.add_handler(CommandHandler("id",id_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,text))
    print("财务机器人独立运行中")
    app.run_polling(drop_pending_updates=True)