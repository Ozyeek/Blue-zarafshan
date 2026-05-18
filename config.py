# ── Bot credentials ─────────────────────────────────────────────
BOT_TOKEN = "8946514101:AAEbqtcSwxSyfFh9SGHyRU5CBW62pnvHC0Q"
ADMIN_USER_ID = 1303154594

# ── Database (Supabase PostgreSQL) ──────────────────────────────
DATABASE_URL = "postgresql://postgres.slsoeonkindqamndrxia:Bakhromov2010@aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres"


# ── Sanity checks ───────────────────────────────────────────────
if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN is missing")

if ADMIN_USER_ID == 0:
    raise ValueError("ADMIN_USER_ID is missing")

if not DATABASE_URL:
    raise ValueError("DATABASE_URL is missing")
