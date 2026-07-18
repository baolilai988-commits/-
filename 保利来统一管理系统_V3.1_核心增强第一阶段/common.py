from datetime import datetime, date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from html import escape
from database import db, get_setting, now_text

def d2(v):
    return Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

def fmt(v):
    return f"{d2(v):,.2f}"

def user_display(user):
    if not user:
        return "未知用户"
    if getattr(user, "username", None):
        return f"@{user.username}"
    name = " ".join(x for x in [getattr(user, "first_name", ""), getattr(user, "last_name", "")] if x).strip()
    return name or str(getattr(user, "id", "未知"))

def ensure_group(chat_id, title, bot_type):
    with db() as conn:
        conn.execute("""
            INSERT INTO bot_groups(chat_id,title,bot_type,bookkeeping_enabled,updated_at)
            VALUES(?,?,?,?,?)
            ON CONFLICT(chat_id) DO UPDATE SET
                title=excluded.title,
                bot_type=excluded.bot_type,
                updated_at=excluded.updated_at
        """, (chat_id, title or "未命名群", bot_type, 1, now_text()))
        conn.commit()

def build_channels():
    with db() as conn:
        rows = conn.execute("""
            SELECT p.*,c.name category_name,c.emoji
            FROM products p LEFT JOIN categories c ON c.id=p.category_id
            WHERE p.enabled=1 AND COALESCE(c.enabled,1)=1
            ORDER BY c.sort_order,p.sort_order,p.id
        """).fetchall()
    if not rows:
        return "目前暂无可用通道。"
    lines = [f"<b>{escape(get_setting('channel_title','🔥 最新通道产品'))}</b>", ""]
    grouped = {}
    global_profit = float(get_setting("global_profit","0.2"))
    for r in rows:
        grouped.setdefault((r["category_name"] or "未分类", r["emoji"] or "📦"), []).append(r)
    for (cat, emoji), items in grouped.items():
        lines.append(f"<b>{escape(emoji)}【{escape(cat)}】</b>")
        lines.append("")
        for i,p in enumerate(items,1):
            profit = float(p["profit"]) if p["profit"] is not None else global_profit
            ext = float(p["upstream_rate"]) + profit
            ext_text = f"{ext:.2f}".rstrip("0").rstrip(".")
            lines += [
                f"<b>{i}. {escape(p['name'])}</b>",
                f"类型：{escape(p['payment_type'] or '未填写')}",
                f"金额：{escape(p['amount_range'] or '未填写')}",
                f"外放：<b>{ext_text}</b>",
            ]
            if p["description"]:
                lines.append(f"说明：{escape(p['description'])}")
            lines.append("")
    if get_setting("show_updated_at","1") == "1":
        lines.append(f"更新时间：{datetime.now():%Y-%m-%d %H:%M}")
    return "\n".join(lines)

def today_range():
    start = datetime.combine(date.today(), datetime.min.time())
    end = start + timedelta(days=1)
    return start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S")

def ledger_totals(chat_id, start=None, end=None):
    sql = """
        SELECT
          COALESCE(SUM(CASE WHEN entry_type='credit' THEN fiat_amount ELSE 0 END),0) fiat,
          COALESCE(SUM(CASE WHEN entry_type='credit' THEN usdt_amount ELSE 0 END),0) credit,
          COALESCE(SUM(CASE WHEN entry_type='debit' THEN usdt_amount ELSE 0 END),0) debit,
          SUM(CASE WHEN entry_type='credit' THEN 1 ELSE 0 END) credit_count,
          SUM(CASE WHEN entry_type='debit' THEN 1 ELSE 0 END) debit_count,
          COUNT(*) total_count
        FROM ledger WHERE chat_id=? AND is_deleted=0
    """
    args=[chat_id]
    if start:
        sql += " AND created_at>=?"
        args.append(start)
    if end:
        sql += " AND created_at<?"
        args.append(end)
    with db() as conn:
        return conn.execute(sql,args).fetchone()