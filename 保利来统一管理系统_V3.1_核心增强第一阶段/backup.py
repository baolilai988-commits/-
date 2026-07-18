import shutil
from datetime import datetime
from config import DB_FILE, BACKUP_DIR
from database import init_db
init_db()
BACKUP_DIR.mkdir(parents=True,exist_ok=True)
dest=BACKUP_DIR/f"baolilai_{datetime.now():%Y%m%d_%H%M%S}.db"
shutil.copy2(DB_FILE,dest)
print("备份完成：",dest)