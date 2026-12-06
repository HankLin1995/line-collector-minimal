# LINE 群組資料收集 API

這是最小可運作的 LINE 群組訊息收集服務：

- FastAPI 應用程式
- SQLite schema 與初始化
- `.env` 設定入口
- 媒體檔案目錄
- 健康檢查 API
- LINE Webhook 簽章驗證及文字、照片、影片、檔案接收
- 群組與使用者名稱：取得 LINE 名稱，也可自訂顯示名稱
- 群組對話總覽：依群組查看文字與媒體訊息

只處理 Bot 已加入群組後收到的新訊息。文字存入 SQLite；媒體內容下載到 `uploads/`，路徑及相關資訊存入 SQLite。

新收到的照片會以 SHA-256 比對檔案內容；相同照片只保存一份檔案，但每次傳送仍保留獨立的訊息紀錄。已存的舊照片不會自動整理；影片和一般檔案目前不做內容去重。

## 結構

```text
app/
├── main.py          # FastAPI 入口
├── api.py           # API 路由
├── names_api.py     # 名稱管理 API
├── config.py        # 環境設定
├── database.py      # SQLite 連線
├── schema.sql       # 資料表結構
├── models.py        # 內部資料模型
├── schemas.py       # API schema
├── line_service.py  # LINE 相關邏輯
└── name_service.py  # 群組與使用者名稱邏輯

data/                # SQLite
uploads/             # 照片、影片、檔案
tests/               # 測試
```

## 啟動

```powershell
Copy-Item .env.example .env
python -m pip install -r requirements.txt
uvicorn app.main:app --reload
```

啟動後可開啟：<http://localhost:8000/health>

## Docker 測試

```powershell
docker compose up -d --build
docker compose ps
```

測試完成後停止：

```powershell
docker compose down
```

SQLite 與媒體檔案分別保存在主機的 `data/`、`uploads/`，重建 Container 不會刪除它們。

## Cloudflare Tunnel

在 Cloudflare 建立遠端管理的 Tunnel，將取得的 Connector Token 填入 `.env`：

```env
CLOUDFLARED_TUNNEL_TOKEN=你的Token
```

於 Cloudflare Tunnel 設定公開主機名稱，服務 URL 填 `http://api:8000`（這是 Docker Compose 網路內的 API 服務名稱）。啟動 API 與 Tunnel：

```powershell
docker compose up -d --build
docker compose ps
```

若 `.env` 沒有 `CLOUDFLARED_TUNNEL_TOKEN`，Compose 會直接提示缺少 Token。

## LINE Webhook

在 `.env` 填入與此 LINE Messaging API Channel 相同的 `LINE_CHANNEL_SECRET` 和 `LINE_CHANNEL_ACCESS_TOKEN`，然後重新執行 `docker compose up -d --build`。在 LINE Developers 的 Messaging API 頁面設定 Webhook URL：

```text
https://test.civil-manager.com/webhook
```

按「驗證」後應顯示成功，並開啟「使用 Webhook」。若要收群組訊息，還需開啟「允許 Bot 加入群組」並將 Bot 加入群組。`GET /health` 可用於檢查服務，但 Webhook 只接受 LINE 的已簽章 `POST` 請求。

媒體在 Webhook 回應後於背景下載；如果 LINE 下載失敗，錯誤會寫入容器日誌，該筆資料的 `file_path` 會保持空白。LINE 重送同一訊息時會再嘗試下載。此最小版不會補抓 Bot 加入前的歷史訊息或 LINE 相簿內容。

若 SQLite 記有媒體路徑但實際檔案遺失，對話 API 會標示該筆媒體無法讀取；LINE 重送該訊息時會重新下載並更新檔案路徑。

## 群組與使用者名稱

收到群組事件後會記下群組 ID、使用者 ID，並嘗試從 LINE 取得群組名稱與成員顯示名稱。自訂名稱會優先顯示，LINE 名稱仍保留。若 LINE 暫時無法提供名稱，會先顯示 ID。

可開啟 `https://test.civil-manager.com/`（或本機 `http://localhost:8000/`）使用簡易管理頁面，搜尋、改名、清除自訂名稱及重新抓取 LINE 名稱。

群組對話總覽位於 `https://test.civil-manager.com/conversations`。左側依最新訊息排列群組並顯示摘要；右側依時間順序閱讀對話，向上載入更早訊息。照片直接顯示縮圖，影片點選後載入，檔案可下載。可搜尋群組與群組內文字，也能直接在對話頁修改群組或成員名稱。

切換「照片牆」可依日期瀏覽該群組的照片，點開放大並切換前後張。網格使用後端產生的縮圖；原圖只在開啟照片時載入。

在照片牆勾選照片後，可批次歸檔至「可用施工照片」。該檢視只顯示已歸檔的照片，也能勾選後批次移出。每次最多處理 100 張；歸檔只在 SQLite 記錄照片訊息 ID，不複製照片檔案。原檔無法讀取的照片不能加入歸檔。

已歸檔照片可逐張設定標籤（最多 10 個，每個最多 30 字）與備註（最多 500 字）。標籤和備註保存在照片訊息上，移出可用區後再次歸檔仍會保留，供後續製作施工照片報表使用。

HermesAgent 只分析已歸檔的照片。AI 標籤自動顯示；人員在頁面修改後，報表優先採用人工標籤，後續 AI 重跑不會覆蓋人工結果。分析失敗會保留錯誤供 Agent 重試，頁面不要求逐張審核。

切換「檔案牆」可依日期查看該群組的檔名、大小與傳送者，點檔名即可下載。影片仍只在對話檢視中顯示。

頁面開啟時每 30 秒自動檢查新訊息，更新群組清單及目前的對話、照片牆或檔案牆；切回分頁時也會檢查。可按「重新整理」立即檢查。這是定期更新，並非 LINE 訊息抵達瞬間的推送。

目前管理頁與管理 API 不需要金鑰。現有 Cloudflare Tunnel 若未另設存取限制，任何知道公開網址的人都能讀取群組訊息與媒體、修改顯示名稱。可在 `/docs` 查看並操作 API：

| 方法 | 路徑 | 用途 |
| --- | --- | --- |
| GET | `/api/groups` | 列出群組 ID 與名稱 |
| GET | `/api/users` | 列出使用者 ID 與名稱 |
| PATCH | `/api/groups/{group_id}` | 設定群組自訂名稱 |
| PATCH | `/api/users/{user_id}` | 設定使用者自訂名稱 |
| POST | `/api/groups/{group_id}/refresh` | 重新取得 LINE 群組名稱 |
| POST | `/api/users/{user_id}/refresh` | 重新取得 LINE 成員名稱 |
| GET | `/api/conversations` | 各群組的訊息數與最新時間 |
| GET | `/api/conversations/{group_id}/messages?limit=30&offset=0` | 分頁讀取群組訊息，最新在前 |
| GET | `/api/conversations/{group_id}/search?q=關鍵字` | 搜尋群組內文字訊息，最多回傳最新 50 筆 |
| GET | `/api/conversations/{group_id}/photos?limit=60&offset=0` | 分頁取得群組照片 |
| GET | `/api/conversations/{group_id}/approved-photos?limit=60&offset=0` | 分頁取得可用施工照片 |
| PATCH | `/api/conversations/{group_id}/photo-archive` | 批次歸檔或移出照片 |
| PATCH | `/api/conversations/{group_id}/approved-photos/{message_id}` | 更新已歸檔照片的標籤與備註 |
| GET | `/api/agent/photos/pending?limit=50&after_id=0` | Agent 取得待分析照片；`include_failed=true` 可包含失敗項目 |
| PUT | `/api/agent/photos/{message_id}/analysis` | Agent 回寫標籤或失敗原因 |
| GET | `/api/report-photos?group_id=...&from_date=2026-12-01&to_date=2026-12-31&tag=鋼筋` | 依群組、臺北日期及標籤查詢可用施工照片 |
| GET | `/api/conversations/{group_id}/files?limit=60&offset=0` | 分頁取得群組檔案 |
| GET | `/api/messages/{message_id}/media` | 讀取單筆照片、影片或檔案 |
| GET | `/api/messages/{message_id}/thumbnail` | 讀取照片縮圖 |

`PATCH` 的 JSON 格式是 `{"custom_name":"工地 A 群"}`；傳入 `null` 可清除自訂名稱，恢復使用 LINE 名稱。已存的舊訊息 ID 會自動加入清單；必要時可用 `refresh` 補抓名稱。

照片歸檔的 `PATCH` 格式是 `{"message_ids":[1,2],"archived":true}`；移出時將 `archived` 設為 `false`。照片 ID 必須屬於網址中的群組。

照片標籤與備註的 `PATCH` 格式是 `{"tags":["基礎工程","鋼筋"],"note":"一樓柱筋完成"}`。`GET /approved-photos` 也會回傳每張照片的 `tags` 與 `note`。

Agent 端點需要在 `.env` 設定 `HERMES_AGENT_TOKEN`，並在每次請求提供 `X-Hermes-Token` 標頭；未設定時回傳 HTTP 503，錯誤金鑰回傳 401。這不影響現有網頁。Agent 可依序取得待分析照片、用 `media_url` 讀取原圖，再回寫：

```json
{"status":"success","tags":["鋼筋","一樓"],"model":"hermes-v1"}
```

若分析失敗，送出 `{"status":"failed","tags":[],"model":"hermes-v1","error":"失敗原因"}`。報表查詢回傳有效標籤、備註、照片 URL、媒體是否存在及標籤來源；最多每頁 100 筆。這些 API 提供資料，尚不包含實際的照片判讀或報表檔案生成。

## Hermes Agent skill

可將 [`.hermes/skills/line-construction-photos/SKILL.md`](.hermes/skills/line-construction-photos/SKILL.md) 交給 Hermes Agent。若 Hermes 在此 Git 專案內執行，依其提示執行 `hermes skills trust`，再開新工作階段；若在其他主機執行，可安裝 GitHub 上的單檔 skill：

```text
hermes skills install https://raw.githubusercontent.com/HankLin1995/line-collector-minimal/main/.hermes/skills/line-construction-photos/SKILL.md
```

在 Hermes 的執行環境另外設定與本專案 `.env` 相同的 `HERMES_AGENT_TOKEN`。不要將 token 寫入 skill 或 Git。skill 說明如何取待分析照片、讀取原圖、回寫 AI 標籤、重試失敗及查詢報表；它本身不會建立定時任務。

### Hermes 與 API 同機使用 Docker

同一份 Compose 的服務預設共用網路，Hermes 容器應設定 `LINE_PHOTO_API_BASE_URL=http://api:8000`，以服務名稱 `api` 連到容器內的 8000 埠。`localhost:8000` 在 Hermes 容器內指向 Hermes 自己；不需要繞經 Cloudflare 公開網址。

若 Hermes 使用另一份 Compose，讓 Hermes 服務加入本專案現有的 `line-collector-minimal_default` 網路：

```yaml
services:
  hermes:
    environment:
      LINE_PHOTO_API_BASE_URL: http://api:8000
      HERMES_AGENT_TOKEN: ${HERMES_AGENT_TOKEN}
    networks:
      - collector

networks:
  collector:
    external: true
    name: line-collector-minimal_default
```

本專案的 API 服務需先啟動，讓該網路存在。請在 Hermes 自己的環境中設定 token，不要把收集服務的整份 `.env` 掛給 Hermes。Agent 寫入 API 仍要求 `X-Hermes-Token`；內網連線只改變容器間的傳輸路徑，既有 Cloudflare Tunnel 對外提供的頁面與 API 路由仍存在。

測試：

```powershell
python -m unittest discover -s tests -v
```

