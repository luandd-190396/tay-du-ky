# Hướng dẫn sử dụng Tây Du Ký

Ứng dụng desktop tự động nhận tín hiệu giao dịch từ Telegram và thực thi lệnh trên MetaTrader 5 (MT5).

> **Phiên bản tài liệu:** dành cho bản phát hành dạng **một file EXE** (`TayDuKy_vX.X.X.exe`).

---

## Mục lục

1. [Yêu cầu hệ thống](#1-yêu-cầu-hệ-thống)
2. [Cài đặt và chạy lần đầu](#2-cài-đặt-và-chạy-lần-đầu)
3. [Đăng nhập Telegram](#3-đăng-nhập-telegram)
4. [Cấu hình MetaTrader 5](#4-cấu-hình-metatrader-5)
5. [Bảng điều khiển (Dashboard)](#5-bảng-điều-khiển-dashboard)
6. [Giao dịch tự động](#6-giao-dịch-tự-động)
7. [Cài đặt: Mapping symbol & Telegram](#7-cài-đặt-mapping-symbol--telegram)
8. [Quản lý nhiều tài khoản MT5 (Admin)](#8-quản-lý-nhiều-tài-khoản-mt5-admin)
9. [Thống kê P/L theo ngày](#9-thống-kê-pl-theo-ngày)
10. [Nhật ký hệ thống](#10-nhật-ký-hệ-thống)
11. [Đăng xuất](#11-đăng-xuất)
12. [Định dạng tín hiệu Telegram](#12-định-dạng-tín-hiệu-telegram)
13. [Dữ liệu được lưu ở đâu?](#13-dữ-liệu-được-lưu-ở-đâu)
14. [Xử lý sự cố thường gặp](#14-xử-lý-sự-cố-thường-gặp)

---

## 1. Yêu cầu hệ thống

| Yêu cầu | Ghi chú |
|---------|---------|
| **Windows 64-bit** | Máy tính cá nhân hoặc VPS Windows |
| **MetaTrader 5** | Đã cài đặt từ broker; biết đường dẫn `terminal.exe` hoặc `terminal64.exe` |
| **Tài khoản Telegram** | Dùng để đăng nhập và nhận tín hiệu |
| **Giấy phép (License)** | Tài khoản Telegram phải được admin kích hoạt trên hệ thống |
| **Internet** | Kết nối ổn định cho Telegram, kiểm tra license và đồng bộ dữ liệu |

**Không cần cài Python** khi dùng bản EXE. Không cần file cấu hình `.env` hay credentials — đã được tích hợp sẵn trong file EXE.

### Hai loại tài khoản

| Role | Mô tả |
|------|-------|
| **User** | Một terminal MT5; cấu hình đường dẫn trong **Cài đặt** |
| **Admin** | Quản lý nhiều tài khoản MT5; có menu **MT5 Accounts**; bật/tắt auto trade riêng từng tài khoản |

Role được xác định từ hệ thống license khi đăng nhập.

---

## 2. Cài đặt và chạy lần đầu

### Bước 1 — Nhận file cài đặt

Admin gửi cho bạn **một file duy nhất**, ví dụ:

```
TayDuKy_v1.0.0.exe
```

### Bước 2 — Đặt file EXE

Nên đặt EXE vào thư mục cố định, ví dụ:

```
C:\TayDuKy\TayDuKy_v1.0.0.exe
```

hoặc trên Desktop. **Không** đặt trong thư mục `Program Files` nếu không có quyền ghi.

### Bước 3 — Chạy ứng dụng

- Double-click file `TayDuKy_v1.0.0.exe`
- Lần đầu mở có thể **chậm hơn** vài giây (bình thường với bản EXE đóng gói)
- Windows SmartScreen có thể cảnh báo — chọn **More info → Run anyway** nếu bạn tin tưởng nguồn file

### Bước 4 — Thư mục dữ liệu tự tạo

Sau lần chạy đầu, app tạo thư mục `data` **cùng chỗ với file EXE**:

```
C:\TayDuKy\
├── TayDuKy_v1.0.0.exe
└── data\               ← session, cấu hình MT5, mapping, logs...
```

> **Quan trọng:** Khi cập nhật bản mới, chỉ thay file EXE và **giữ nguyên** thư mục `data\` để không mất session Telegram và cấu hình đã lưu.

---

## 3. Đăng nhập Telegram

Màn hình đầu tiên: **Tây Du Ký | Đăng nhập Telegram**

### Quy trình đăng nhập

| Bước | Nội dung | Thao tác |
|------|----------|----------|
| **1/3** | Số điện thoại Telegram | Nhập SĐT (kèm mã quốc gia, ví dụ `+84...`) → bấm **GỬI OTP** |
| **2/3** | Mã OTP | Nhập mã Telegram gửi → bấm **XÁC THỰC OTP** |
| **3/3** | Mật khẩu 2FA | Chỉ hiện nếu tài khoản bật 2FA → bấm **XÁC THỰC 2FA** |
| **Hoàn tất** | Session đã lưu | App chuyển sang bước tiếp theo |

### Lần mở sau

Nếu session còn hợp lệ, app **tự đăng nhập** — không cần nhập OTP lại.

### Kiểm tra license

Sau đăng nhập, hệ thống kiểm tra giấy phép. Nếu chưa được cấp hoặc hết hạn, app sẽ thông báo và **không cho vào** bảng điều khiển. Liên hệ admin để kích hoạt/gia hạn.

### Chuyển ngôn ngữ

Bấm nút **EN** / **VI** ở góc màn hình đăng nhập (và cả trên dashboard).

---

## 4. Cấu hình MetaTrader 5

Sau khi đăng nhập thành công, màn hình **CHỌN TERMINAL MT5** xuất hiện (trừ khi đã lưu cấu hình trước đó).

### Các bước

1. Bấm **CHỌN FILE**
2. Trỏ tới file MT5 của broker, thường là một trong các đường dẫn:
   - `C:\Program Files\MetaTrader 5\terminal64.exe`
   - `C:\Program Files\<Tên Broker> MetaTrader 5\terminal64.exe`
3. Bấm **MỞ MT5 VÀ TIẾP TỤC**
4. MT5 mở ở **chế độ thu nhỏ** — hãy **đăng nhập tài khoản trading** trên MT5 nếu chưa đăng nhập, và chọn **Lưu mật khẩu**

### Lưu ý

- Đường dẫn MT5 được lưu local — lần sau không cần chọn lại
- MT5 phải **đang chạy và đã đăng nhập** để app đọc balance, mở lệnh
- Role **User** có thể đổi đường dẫn sau tại **Cài đặt → Cấu hình MT5 của bạn**

---

## 5. Bảng điều khiển (Dashboard)

Sau khi MT5 sẵn sàng, bạn vào **Bảng điều khiển**.

### Menu bên trái

| Mục | Chức năng |
|-----|-----------|
| **Tổng quan** | Trạng thái hệ thống, tài khoản, tín hiệu, vị thế, log nhanh |
| **MT5 Accounts** | *(Chỉ Admin)* Quản lý nhiều tài khoản MT5 |
| **Thống kê P/L ngày** | Lịch lợi nhuận theo ngày trong tháng |
| **Cài đặt** | Mapping symbol, cấu hình kênh Telegram |
| **Nhật ký** | Xem file log theo từng ngày |

### Thanh trên cùng

- **Chọn MT5** *(Admin)* — chuyển account đang xem metrics
- **Giao dịch tự động BẬT/TẮT** — bật/tắt nhận và xử lý tín hiệu
- **Cài đặt nhanh** — mở trang Cài đặt
- **EN / VI** — đổi ngôn ngữ

### Trang Tổng quan

**Thẻ trạng thái (4 ô):**

| Ô | Ý nghĩa |
|---|---------|
| Telegram | Trạng thái kết nối, @username |
| MT5 | Server / login hoặc tên tài khoản |
| Giấy phép | Trạng thái license, ngày hết hạn |
| Giao dịch tự động | Đang bật / Đang tạm dừng |

**Tài khoản:** Số dư, Vốn chủ sở hữu, Lợi nhuận tạm tính, Ký quỹ, Đòn bẩy… (cập nhật liên tục).

**Tín hiệu mới nhất:** Bảng các tín hiệu vừa nhận từ Telegram và trạng thái xử lý.

**Vị thế đang mở:** Các lệnh đang chạy trên MT5.

**Nhật ký hệ thống:** Log thời gian thực (thành công, cảnh báo, lỗi).

---

## 6. Giao dịch tự động

Nút **Giao dịch tự động** trên thanh trên cùng:

| Trạng thái | Hành vi |
|------------|---------|
| **BẬT** | App lắng nghe Telegram, nhận tín hiệu mới và gửi lệnh MT5 |
| **TẮT** | Dừng lắng nghe; không xử lý tín hiệu mới |

### Admin — hai tầng điều khiển

1. Toggle **Giao dịch tự động** toàn cục phải **BẬT**
2. Từng tài khoản MT5 trong **MT5 Accounts** phải bật cột **Auto trade**

Tín hiệu chỉ được gửi tới các tài khoản MT5 có **Auto trade = Bật**.

### Lưu ý quan trọng

- App **chỉ xử lý tin nhắn mới** sau khi listener đã kết nối — **không** đọc lại tin cũ trong group
- License hết hạn hoặc bị khóa → giao dịch tự động bị tắt

---

## 7. Cài đặt: Mapping symbol & Telegram

Vào menu **Cài đặt** ở sidebar.

### 7.1. Mapping Symbol

Tín hiệu Telegram thường dùng tên symbol chuẩn (ví dụ `XAUUSD`), nhưng broker MT5 có thể dùng tên khác (ví dụ `XAUUSDm`, `GOLD`).

| Cột | Ý nghĩa |
|-----|---------|
| Signal symbol | Symbol trong tin nhắn Telegram |
| Broker symbol | Symbol thực tế trên MT5 của bạn |

**Thêm mapping:** Bấm **Thêm mapping** → nhập cặp symbol → **Lưu**.

> Nếu thiếu mapping, lệnh có thể thất bại vì MT5 không tìm thấy symbol.

### 7.2. Cấu hình MT5 (User)

Role **User** thấy mục **Cấu hình MT5 của bạn** — chọn lại đường dẫn `terminal.exe` nếu cần.

### 7.3. Telegram Configs

Cấu hình group/channel mà app sẽ lắng nghe tín hiệu:

1. Bấm **Tải danh sách Telegram** — app lấy danh sách group/channel từ tài khoản đã đăng nhập
2. Bấm **Thêm config** → chọn Channel/Group
3. Nhập **Topic ID** nếu group có nhiều topic (để trống nếu không dùng topic)
4. **Lưu**

Có thể thêm **nhiều** channel/topic. Sau khi thêm hoặc xóa, listener tự tải lại cấu hình.

---

## 8. Quản lý nhiều tài khoản MT5 (Admin)

Menu **MT5 Accounts** (chỉ hiện với role Admin).

### Thêm tài khoản MT5

1. Bấm **Thêm tài khoản MT5** (hoặc tương đương trong dialog)
2. Nhập:
   - **Tên tài khoản** — tên gợi nhớ (ví dụ: `ICMarkets Demo 01`)
   - **Đường dẫn terminal.exe** — file MT5 riêng cho broker/account đó
   - **Lot mặc định** — khối lượng mặc định khi mở lệnh
3. Bấm **Lưu tài khoản**

### Các thao tác trên bảng

| Thao tác | Mô tả |
|----------|-------|
| **Đặt active** | Chọn account dùng để hiển thị metrics và P/L |
| **Mở MT5** | Khởi động terminal tương ứng (thu nhỏ) |
| **Auto trade** | Bật/tắt giao dịch tự động cho từng account |
| **Sửa / Xóa** | Cập nhật hoặc xóa cấu hình |

Khi có tín hiệu mới, app xử lý **song song** trên tất cả account có Auto trade bật.

---

## 9. Thống kê P/L theo ngày

Menu **Thống kê P/L ngày**:

- Lịch theo tháng — bấm `<` `>` để đổi tháng
- Mỗi ngày hiển thị P/L (lãi/lỗ) từ lịch sử giao dịch MT5
- Thẻ tổng hợp: **Tổng P/L**, **Ngày tốt nhất**, **Ngày tệ nhất**, **Tỷ lệ thắng**, **Số ngày giao dịch**

Dữ liệu lấy từ MT5 account đang **active**.

---

## 10. Nhật ký hệ thống

### Log trên Tổng quan

Phần **Nhật ký hệ thống** ở cuối trang Tổng quan — hiển thị sự kiện thời gian thực.

### Trang Nhật ký

Menu **Nhật ký** — xem file log theo ngày (`YYYY-MM-DD.log`):

- Chọn file bên trái → xem nội dung chi tiết bên phải
- File log cũ hơn **5 ngày** tự động xóa khi khởi động app

---

## 11. Đăng xuất

Ở cuối sidebar, thẻ **Hồ sơ** hiển thị tên Telegram và ID.

Bấm **Đăng xuất Telegram**:

1. Xác nhận đăng xuất
2. App dừng listener và **xóa session Telegram** trên máy
3. Quay về màn hình đăng nhập

> Đăng xuất **không xóa** cấu hình MT5, mapping symbol hay danh sách MT5 accounts.

---

## 12. Định dạng tín hiệu Telegram

Tin nhắn tín hiệu cần có dạng **key: value** mỗi dòng:

### Mở lệnh thị trường

```
Symbol: EURUSD
Type: BUY
Comment: SIGNAL001
SL: 1.0800
TP: 1.0900
```

```
Symbol: XAUUSD
Type: SELL
Comment: SIGNAL002
```

### Lệnh LIMIT

```
Symbol: EURUSD
Type: BUY LIMIT
Price: 1.0850
Comment: SIGNAL003
SL: 1.0800
TP: 1.0900
```

### Cập nhật SL/TP

```
Symbol: EURUSD
Type: UPDATE BUY
Comment: SIGNAL001
SL: 1.0810
TP: 1.0910
```

### Đóng lệnh

```
Symbol: EURUSD
Type: CLOSE BUY
Comment: SIGNAL001
```

### Đóng một phần

```
Symbol: EURUSD
Type: PARTIAL CLOSE BUY
Comment: SIGNAL001
ClosedVolume: 0.05
RemainingVolume: 0.05
```

### Các trường bắt buộc

| Trường | Bắt buộc | Ghi chú |
|--------|----------|---------|
| `Symbol` | Có | Tên symbol trong tín hiệu |
| `Type` | Có | BUY, SELL, BUY LIMIT, CLOSE BUY, … |
| `Comment` | Có | Dùng để khớp lệnh khi đóng/cập nhật |
| `Price` | Có với LIMIT | Giá đặt lệnh chờ |
| `ClosedVolume` | Có với PARTIAL CLOSE | Khối lượng đóng |
| `RemainingVolume` | Có với PARTIAL CLOSE | Khối lượng còn lại (≥ 0) |

### Trạng thái xử lý trên dashboard

| Trạng thái | Ý nghĩa |
|------------|---------|
| Nhận | Đã nhận tín hiệu |
| Đã mở | Mở lệnh thành công |
| Đã cập nhật | Cập nhật SL/TP thành công |
| Đã đóng | Đóng lệnh thành công |
| Đã đóng một phần | Đóng một phần thành công |
| Thất bại | Lỗi khi xử lý |
| Bỏ qua | Không xử lý (auto trade tắt, không có account, …) |

---

## 13. Dữ liệu được lưu ở đâu?

Tất cả dữ liệu cá nhân nằm trong thư mục `data\` cạnh file EXE:

```
data\
├── app_state.json          # Số điện thoại, đường dẫn MT5, ngôn ngữ...
├── sessions\               # Session Telegram
├── mt5_accounts.db         # Danh sách MT5 (Admin)
├── symbol_mappings.db      # Mapping symbol
├── comment_aliases.db      # Đồng bộ comment multi-MT5
├── telegram_configs.db     # Cấu hình kênh Telegram
└── logs\
    └── 2026-07-10.log      # Nhật ký theo ngày
```

### Sao lưu

Copy toàn bộ thư mục `data\` để backup session và cấu hình.

### Cập nhật bản mới

1. Đóng app
2. Thay file `TayDuKy_vX.X.X.exe` mới
3. **Giữ nguyên** thư mục `data\`
4. Mở app — không cần đăng nhập lại (nếu session còn hạn)

---

## 14. Xử lý sự cố thường gặp

### App không mở / báo lỗi Windows

- Chạy EXE từ thư mục có quyền ghi (Desktop, `C:\TayDuKy\`, …)
- Tắt antivirus tạm thời để thử (một số AV chặn EXE PyInstaller)
- Đảm bảo dùng Windows 64-bit

### Không nhận được OTP

- Kiểm tra số điện thoại đúng định dạng quốc tế (`+84...`)
- Mở Telegram trên điện thoại xem có tin nhắn OTP không
- Bấm **NHẬP LẠI** và thử lại

### License không hợp lệ

- Liên hệ admin kiểm tra tài khoản trên hệ thống license
- Đảm bảo `status = active` và chưa hết hạn

### MT5 không kết nối / không mở lệnh

- MT5 đã mở và **đã đăng nhập** tài khoản trading?
- Đường dẫn `terminal.exe` còn đúng sau khi cài lại MT5?
- Symbol đã **mapping** đúng tên broker?
- **Giao dịch tự động** đang BẬT?
- *(Admin)* Account đó có bật **Auto trade**?

### Không nhận tín hiệu từ Telegram

- **Giao dịch tự động** phải BẬT
- Đã cấu hình đúng channel trong **Cài đặt → Telegram Configs**?
- Topic ID đúng (nếu group dùng topic)?
- Tin nhắn gửi **sau** khi app đã kết nối listener
- Định dạng tin đúng (Symbol, Type, Comment…)

### Cập nhật EXE mà mất cấu hình

- Kiểm tra thư mục `data\` còn cạnh file EXE mới không
- Nếu chạy EXE ở vị trí khác, `data\` sẽ tạo mới ở vị trí đó

### Đổi máy / chuyển sang máy khác

1. Copy file EXE + thư mục `data\` sang máy mới, **hoặc**
2. Cài EXE mới và đăng nhập Telegram lại, cấu hình lại MT5/mapping

---

## Liên hệ hỗ trợ

Khi cần hỗ trợ, gửi cho admin:

- Phiên bản EXE (tên file, ví dụ `TayDuKy_v1.0.0.exe`)
- Số điện thoại / Telegram ID
- Ảnh chụp màn hình lỗi
- File log ngày gặp lỗi (`data\logs\YYYY-MM-DD.log`)

---

*Tây Du Ký — Hướng dẫn sử dụng cho người dùng cuối*
