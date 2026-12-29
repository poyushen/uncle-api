# uncle-api

## Installation
- use `python3.12`
```bash
pip3 install -r requirements.txt
```

## Run
```bash
uvicorn api:app --host [host] --port [port]
```

## 團 ID 資料庫遷移

`migrate_group_id.py` 沿用 `db.py` 的 SQL Server 連線設定，但必須明確指定目標資料庫，不會自動使用正式庫。先將備份還原成可寫的測試資料庫，並使用有 `SELECT`、`UPDATE`、`ALTER` 和建立外鍵所需權限的帳號。

```bash
# 只檢查，不寫入
python migrate_group_id.py --database PRAISE_BACKUP
# 實際執行，兩個資料庫名稱必須相同
python migrate_group_id.py --database PRAISE_BACKUP --apply --confirm-database PRAISE_BACKUP
```

遷移會在同一筆交易中新增旅行團主鍵 `團ID`、依既有出團日期回填團員的 `團ID`，並加上外鍵及 `(團ID, 客戶ID)` 唯一限制。若發現日期重複、團員沒有對應旅行團，或團 ID 的結構未完整建立，會停止而不繼續寫入。若兩張表已完成遷移，會跳過並回傳成功。

若舊版的旅行團表以 `出團日期` 為主鍵、團員表以 `客戶ID + 出團日期` 為主鍵，腳本會在回填驗證後，於同一交易內將它們改為 `團ID` 及 `團ID + 客戶ID`。不必手動刪主鍵。若有外鍵引用舊主鍵、其他唯一索引仍會限制同日多團，或主鍵欄位組合不同，腳本會停止，請先由管理員確認相依關係。

Windows 登入時既有的 `run.vbs` 會啟動 `autorun.bat`。批次檔先檢查並在必要時遷移，再啟動網站；兩者都使用 `UNCLE_DB_NAME`（預設 `PRAISE`）及 `db.py` 的連線設定。如果遷移失敗，網站不會啟動，原因可查看同目錄的 `migration.log`。首次在另一台電腦執行前，請先核對 SQL Server 和資料庫名稱、備份目標資料庫，並停止舊版程式寫入。若 SQL Server 登入時還沒就緒，可等它啟動後再執行批次檔。舊版不支援遷移後的寫入，也不能辨認同日多團。

新版需要已完成遷移的資料庫。先在 `../uncle-frontend` 執行 `npm run build`，再從此目錄啟動連到測試庫的獨立網站（不影響 `8000` 上的舊站）：

```bash
UNCLE_DB_NAME=PRAISE_BACKUP UNCLE_BUILD_DIR=../uncle-frontend/build \
  python -m uvicorn api:app --host 127.0.0.1 --port 8001
```

開啟 `http://localhost:8001/group/` 試用。未指定 `UNCLE_DB_NAME` 時預設連線到 `PRAISE`；正式庫完成遷移前，不要直接用預設設定啟動新版。旅行團詳情和團員 API 改用 `group_id`。可同日新增多團，`POST /api/group/` 回傳資料庫產生的 `團ID`，並可在同一筆交易建立 `members`。
