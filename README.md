# Telegram Desktop Login App

App desktop Python cho phep dang nhap Telegram bang so dien thoai, luu session local, day thong tin account len Google Sheets, sau do chon `terminal.exe` cua MT5 va mo MT5 o che do thu nho. Man hinh chinh su dung `PySide6` va bo icon SVG noi bo phong cach Fluent.

## Cau truc thu muc

```text
.
|-- app/
|   |-- config/
|   |   `-- settings.py
|   |-- services/
|   |   |-- app_state.py
|   |   |-- google_sheets.py
|   |   |-- mt5_trade_service.py
|   |   |-- mt5_launcher.py
|   |   |-- signal_models.py
|   |   |-- signal_parser.py
|   |   |-- telegram_signal_listener.py
|   |   `-- telegram_auth.py
|   |-- ui/
|   |   |-- dashboard_window.py
|   |   `-- login_window.py
|   `-- main.py
|-- credentials/
|-- data/
|   |-- app_state.json
|   `-- sessions/
|-- images/
|   |-- background-login.png
|   `-- logo.png
|-- .env.example
|-- main.py
`-- requirements.txt
```

## Cai dat

1. Tao virtual environment va cai dependency:

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

2. Tao file `.env` tu `.env.example` va dien:
   - `TELEGRAM_API_ID`
   - `TELEGRAM_API_HASH`
   - `GOOGLE_SERVICE_ACCOUNT_FILE`
   - `GOOGLE_SHEET_ID`
   - `GOOGLE_WORKSHEET_NAME`
   - `CHANNEL_ID`
   - `TOPIC_ID`
   - `MT5_DEFAULT_LOT`
   - `MT5_MAGIC_NUMBER`
   - `MT5_DEVIATION`

3. Dat service account JSON cua Google vao `credentials/`.

4. Chay app:

```powershell
python main.py
```

## Build Windows EXE

App duoc build theo dang `--onedir` de PySide6, MetaTrader5 va process xu ly nhieu MT5 hoat dong on dinh.

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-build.txt
.\build.ps1 -SkipInstall
```

Ket qua nam tai:

```text
dist/TayDuKy/
|-- TayDuKy.exe
|-- data/
`-- _internal/
```

Truoc khi build, tao `.env` va dat `credentials/google-service-account.json` tren **may build** (khong commit). Script build se doc cac file nay, nhung gia tri vao bytecode cua EXE, roi xoa file tam `embedded_config.py`.

`build.ps1` **khong** sao chep `.env` hay `credentials/*.json` dang file rieng vao `dist/`. Du lieu session, DB va log se duoc tao trong `data/` canh file EXE.

## Ghi chu

- Session Telegram duoc luu tai `data/sessions/`.
- Duong dan `terminal.exe` cua MT5 duoc luu tai `data/app_state.json`.
- Neu session cua so dien thoai da hop le, app se bo qua buoc nhap OTP va dang nhap truc tiep.
- Google Sheet hien tai duoc dong bo theo cau truc: `telegram_id`, `phone`, `expires_at`, `status`, `note`. Khi dang nhap lai, app chi cap nhat `telegram_id` va `phone`, con `expires_at/status/note` se duoc giu nguyen de ban quan ly license thu cong.
- App kiem tra license truoc khi vao dashboard. Chi `status=active` va `expires_at` con han moi duoc phep vao man hinh chinh.
- Khi dashboard dang mo, app se tu kiem tra lai license theo timer; neu het han hoac bi doi `status`, app se chuyen sang man hinh khoa license rieng.
- Nguoi dung cuoi chi nhap so dien thoai, OTP va 2FA. `TELEGRAM_API_ID` va `TELEGRAM_API_HASH` duoc doc tu `.env`.
- Sau khi login Telegram thanh cong, app chuyen sang man hinh chon `terminal.exe`, mo MT5 dang thu nho, roi dua nguoi dung vao man hinh chinh.
- Dashboard se lang nghe tin nhan moi tu `CHANNEL_ID` va loc theo `TOPIC_ID` (neu co).
- Tin nhan Telegram phai co dinh dang `Symbol / Type / Price / SL / TP / Comment`. Truong `Comment` duoc dung de map voi `comment` cua order/position tren MT5.
- Dong mot phan vi the dung format `Type: PARTIAL CLOSE BUY|SELL`, kem `ClosedVolume` va `RemainingVolume`. App tinh ty le `ClosedVolume / (ClosedVolume + RemainingVolume)` va ap dung ty le do cho volume rieng cua tung MT5. Volume dong duoc lam tron xuong theo lot step; neu nho hon lot toi thieu thi MT5 do bo qua.

```text
Symbol: EURUSD
Type: PARTIAL CLOSE BUY
ClosedVolume: 0.03
RemainingVolume: 0.07
Comment: abc123
```
- `BUY LIMIT`, `SELL LIMIT`, `BUY`, `SELL` se tao lenh moi tren MT5 voi lot mac dinh `MT5_DEFAULT_LOT`.
- `UPDATE ...` se tim pending order truoc, neu khong co se tim position dang mo theo `comment` de cap nhat.
- `CLOSE ...` se dong/xoa tat ca pending order va position dang khop `comment`.
- Dashboard cap nhat real-time 3 khu vuc: `Tin hieu moi nhat`, `Vi the dang mo`, `Nhat ky he thong`.
- App khong replay lai lich su tin nhan cu khi mo dashboard; chi xu ly tin nhan moi phat sinh tu luc listener bat dau.
