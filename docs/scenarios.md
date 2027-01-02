# Các tình huống thành công và thất bại

Tài liệu này liệt kê các tình huống có thể xảy ra trong thực tế với từng chức năng của EventHub: code hiện tại xử lý thế nào và hướng giải quyết nếu còn hở. Danh sách được rút ra từ code tại commit `97d490e`. Các mục có ghi "đã test thật" đã được kiểm chứng với SePay ở chế độ Test.

Ký hiệu: ✅ code đã xử lý đúng. ⚠️ code chưa xử lý, hoặc có rủi ro khi chạy thật; cột cuối là hướng giải quyết đề xuất.

---

## 1. Đăng ký, đăng nhập, quên mật khẩu (`app/auth/router.py`)

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 1 | Đăng ký hợp lệ | ✅ 201, tạo tài khoản với role `customer` | — |
| 2 | Email đã tồn tại, kể cả khác chữ hoa/thường | ✅ 409 `EMAIL_TAKEN`. DB có unique index trên `lower(email)` | — |
| 3 | Hai request đăng ký cùng email cùng lúc | ✅ Unique index trong DB chặn, request sau nhận 409 | — |
| 4 | Mật khẩu ngắn hơn 10 ký tự, chỉ có chữ số (số điện thoại), hoặc nằm trong 100.000 mật khẩu hay gặp nhất; email sai định dạng | ✅ 422 `VALIDATION_ERROR`. (đã sửa) Trước đây `1234567890` và `password12` vẫn được nhận | — |
| 5 | Tự gửi `role: admin` khi đăng ký | ✅ Bị bỏ qua, luôn là `customer` | — |
| 6 | Đăng nhập đúng | ✅ Nhận JWT, hết hạn sau 7 ngày với khách, 12 giờ với organizer và admin | — |
| 7 | Sai mật khẩu hoặc email không tồn tại | ✅ Cùng trả 401 `INVALID_CREDENTIALS` với thời gian xử lý như nhau, nên không dò ra được email nào có tài khoản | — |
| 8 | Dò mật khẩu hàng nghìn lần | ✅ Trong 15 phút chỉ được sai 10 lần cho mỗi cặp tài khoản và IP, 100 lần cho mỗi IP, 50 lần cho mỗi tài khoản từ mọi IP. Quá thì 429 `RATE_LIMITED`. Đăng nhập đúng không bị đếm. Redis lỗi thì bỏ qua giới hạn | Kẻ gian có từ 5 IP trở lên vẫn khoá được đăng nhập của một tài khoản tối đa 15 phút. Phiên đang đăng nhập không bị ảnh hưởng |
| 9 | Quên mật khẩu với email có thật | ✅ 202, gửi link có hạn 30 phút. DB chỉ lưu hash của token | — |
| 10 | Quên mật khẩu với email không tồn tại | ✅ Vẫn trả 202, nên không lộ email nào có tài khoản | — |
| 11 | Gửi yêu cầu quên mật khẩu liên tục | ✅ Tối đa 3 lần mỗi giờ cho mỗi email, 30 lần mỗi giờ cho mỗi IP. Email không tồn tại cũng bị đếm, nên 429 không làm lộ tài khoản | — |
| 12 | Dùng link reset hai lần, hoặc hai tab dùng cùng lúc | ✅ Một lệnh UPDATE có điều kiện, chỉ một lần thành công. Lần sau nhận 422 `INVALID_RESET_TOKEN` | — |
| 13 | Link quá 30 phút, hoặc token sai | ✅ 422 `INVALID_RESET_TOKEN` | — |
| 14 | Có nhiều link reset rồi dùng một link | ✅ Các link còn lại cũng bị vô hiệu | — |
| 15 | Gửi email reset thất bại (SMTP lỗi) | ✅ (đã sửa) Yêu cầu chỉ ghi sự kiện `PasswordResetRequested` `{user_id}` vào outbox. Worker tạo token, gửi email, và thử lại theo outbox nếu SMTP lỗi; mỗi lần thử một token mới, nên outbox không bao giờ chứa token | — |
| 16 | Link reset trỏ tới trang nào | ✅ (đã sửa) `{FRONTEND_URL}/reset-password#token=...`. Production không khởi động nếu `FRONTEND_URL` không bắt đầu bằng `https://` | Frontend phải có trang `/reset-password` (roadmap 3.10) |
| 17 | Đổi mật khẩu vì bị lộ, nhưng kẻ gian đang giữ JWT cũ | ✅ Đổi mật khẩu, đặt lại mật khẩu và `POST /auth/logout-all` ghi `users.tokens_valid_after`; token có `iat` cũ hơn bị 401 ngay. (đã sửa) Link đặt lại mật khẩu gửi trước thời điểm đó cũng bị từ chối, kể cả khi đang được dùng đúng lúc chủ tài khoản đổi mật khẩu. Đăng nhập và đổi mật khẩu bằng mật khẩu cũ cũng vậy | Nếu kẻ gian còn đọc được hộp thư thì vẫn xin được link mới: phải bảo vệ hộp thư trước |
| 162 | Kẻ lạ đăng ký bằng email của người khác, tên là một đoạn quảng cáo kèm link | ✅ (đã sửa) Email xác minh, email đổi địa chỉ và email đặt lại mật khẩu không in tên nữa. Tên chỉ có một dòng, không nhận link và ký tự điều khiển. Trước khi sửa, người lạ nhận được nguyên đoạn đó từ tên miền của EventHub | — |
| 163 | Kẻ gian đổi được mật khẩu của khách | ✅ (đã sửa) Email của tài khoản được báo ngay, dù đổi bằng mật khẩu cũ hay bằng link đặt lại; địa chỉ gửi được chốt lúc đổi, nên đổi email ngay sau đó cũng không giấu được. Địa chỉ chưa xác minh hoặc bị trả thư thì không gửi | — |

## 2. Token và phân quyền (`app/auth/security.py`)

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 18 | Không có token, hoặc token sai hay hết hạn, khi gọi API cần đăng nhập | ✅ 401 `UNAUTHENTICATED` | — |
| 19 | Token hết hạn khi xem trang công khai | ✅ Được coi là khách vãng lai, không báo lỗi | — |
| 20 | Gọi API của role khác, ví dụ customer gọi `/admin/*` | ✅ 403 `FORBIDDEN` | — |
| 21 | Admin đổi role của user | ✅ Có hiệu lực ngay ở request kế tiếp, vì role được đọc từ DB mỗi lần. (đã sửa) Chỉ user đã xác minh email mới lên được organizer hoặc admin, nếu không thì 409: người đăng ký trước một địa chỉ chưa chắc là chủ của nó. Hạ về customer thì luôn được | — |
| 22 | Token hết hạn giữa lúc đang thanh toán | ✅ Token của khách sống 7 ngày, organizer và admin 12 giờ; vẫn thu hồi được ngay (#17). (đã sửa) Hạn tính theo role hiện tại, nên khách được lên organizer hoặc admin không mang theo token 7 ngày | — |
| 23 | Admin tự hạ role của chính mình | ✅ (đã sửa) 409. Hai admin hạ role nhau cùng lúc thì một người thành công, người kia nhận 403, nên luôn còn ít nhất một admin | — |
| 24 | Đổi customer thành organizer khi người đó đang có đơn | ✅ `GET /orders/{id}`, `/me/orders`, `/me/tickets` mở cho mọi role, vẫn chỉ trả đơn và vé của chính người gọi | — |

## 3. Xem danh sách show (công khai, `app/catalog/router.py`)

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 25 | Liệt kê show | ✅ Chỉ hiện show đã `PUBLISHED` và chưa diễn ra. Có giá thấp nhất và số ghế còn trống | — |
| 26 | Lọc theo thành phố hoặc khoảng ngày, phân trang | ✅ | — |
| 27 | Cursor phân trang bị sửa hoặc hỏng | ✅ 422 với lỗi chỉ vào `cursor` | — |
| 28 | Gõ `city=hanoi` trong khi dữ liệu là `Hanoi` | ✅ So `lower(city)` qua index `ix_venues_city`; `GET /cities` cho frontend danh sách chọn | — |
| 29 | Xem sự kiện chưa duyệt | ✅ 404 với người lạ. Chủ sự kiện và admin thì xem được | — |
| 30 | Sơ đồ ghế của show chưa publish | ✅ 404. Riêng organizer của sự kiện và admin xem được | — |
| 31 | Sơ đồ ghế hiện `HELD` dù lượt giữ đã quá hạn | ✅ (đã sửa) Ghế hiện `AVAILABLE` và người khác giữ được ngay khi quá hạn, kể cả lúc worker dừng. Worker dọn lại sau tối đa khoảng 10 giây (`test_overdue_seats_sell_while_the_worker_is_down`). (đã sửa 02/01/2027) Organizer cũng chặn được ghế đó ngay | — |
| 32 | Nhiều người cùng mở sơ đồ ghế khi mở bán | ✅ Sơ đồ ghế, danh sách show và trang sự kiện đã publish được cache 2 giây trong Redis. Lúc cache hết hạn, những người mở cùng lúc dùng chung một lượt đọc DB ở mỗi process. Giữ ghế luôn kiểm tra lại trong DB | — |
| 160 | Một máy gọi dồn `GET /shows`, mỗi lần một `from` khác để né cache | ✅ (đã sửa) Số ghế trống được đếm riêng, mỗi show một lần mỗi 2 giây ở mỗi process, nên trang không có trong cache cũng rẻ. `from` và `to` làm tròn về phút. nginx cho mỗi địa chỉ 50 trang công khai mỗi giây, quá thì 429. Trước khi sửa, 100 kết nối gọi dồn làm p95 của giữ ghế và webhook lên hơn 2 giây | Nhiều IP cùng gọi thì cần Cloudflare chặn |
| 161 | Người lạ gửi dồn file 6 MB vào `POST /events/{id}/poster` mà không đăng nhập | ✅ (đã sửa) Quyền của người gửi được kiểm tra trước khi đọc file, và nginx chỉ nhận 4 file cùng lúc từ một địa chỉ. Trước khi sửa, FastAPI chép cả file vào bộ nhớ rồi mới trả 401: 40 file cùng lúc làm một API giới hạn 256 MB bị giết | — |

## 4. Organizer: sự kiện, poster, show, hạng vé, doanh thu

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 33 | Tạo sự kiện | ✅ Trạng thái `DRAFT` | — |
| 34 | Sửa sự kiện `DRAFT` hoặc `REJECTED` | ✅ Sửa sự kiện `REJECTED` sẽ đưa nó về `DRAFT`. (đã sửa) Chỉ sửa suất diễn hay hạng vé cũng vậy | — |
| 35 | Sửa sự kiện `PENDING_REVIEW` hoặc `PUBLISHED` | ✅ 409 `INVALID_STATE` | — |
| 36 | Sự kiện đã publish bị gõ sai tiêu đề | ✅ Admin sửa tiêu đề và mô tả bằng `PATCH /admin/events/{id}`, nhật ký giữ cả bản cũ và mới. Không phải duyệt lại | — |
| 37 | Sửa hoặc xem sự kiện của organizer khác | ✅ 404 nếu sự kiện chưa publish, 403 nếu đã publish | — |
| 38 | Poster là JPEG, PNG hoặc WebP, tối đa 5 MB | ✅ Nhận diện bằng nội dung file chứ không bằng tên file. Sự kiện quay về `DRAFT` | — |
| 39 | Poster lớn hơn 5 MB, hoặc là file `.exe` đổi tên thành `.jpg` | ✅ 422 `FILE_TOO_LARGE` hoặc `UNSUPPORTED_FILE` | — |
| 40 | Đổi poster khi sự kiện đã publish | ✅ 409. (đã sửa) Sự kiện được gửi duyệt trong lúc ảnh đang được ghi cũng nhận 409, `poster_url` không đổi | — |
| 41 | Poster cũ khi thay poster mới | ✅ Bị xoá khỏi bucket sau khi poster mới được lưu | — |
| 42 | Chạy nhiều instance app | ✅ Poster nằm trên object storage (MinIO ở dev, R2 ở production), mọi instance cùng thấy | — |
| 43 | Upload file hàng GB | ✅ nginx dừng request ngay khi vượt giới hạn: 6 MB cho poster, 64 KB cho mọi đường dẫn khác, 1 MB ở tên miền admin. Khách nhận 413 `FILE_TOO_LARGE`. Ở dev không có nginx, app vẫn nhận hết body rồi mới trả 422 | — |
| 44 | Gửi duyệt sự kiện không có show nào | ✅ 409. (đã sửa) Gửi duyệt và thêm hay xoá show của cùng sự kiện chạy lần lượt. Show duy nhất bị xoá đúng lúc gửi duyệt thì gửi duyệt nhận 409, và admin luôn duyệt đúng những show họ thấy | — |
| 45 | Thêm show vào sự kiện đã publish | ✅ 409 | — |
| 46 | Show có giờ bắt đầu trong quá khứ, hoặc gõ nhầm năm | ✅ 422. (đã sửa) Giờ diễn phải trong vòng 5 năm tới. Trước đó, một show năm 9999 làm `GET /shows` trả 500 cho mọi người | — |
| 47 | Một khu ghế của venue không thuộc hạng vé nào, thuộc hai hạng, hoặc không tồn tại | ✅ 422, kèm danh sách khu của venue | — |
| 48 | Hai hạng vé trùng tên | ✅ 422 | — |
| 49 | Đổi giờ diễn của show **đã publish và đã bán vé** | ✅ Show đã có đơn `PAID` thì organizer nhận 409. Chỉ admin đổi được bằng `PATCH /admin/shows/{id}`, có ghi nhật ký, và mọi người có vé (cả khách mời) nhận email `ShowChanged`. (đã sửa) Đơn đang chờ tiền (`PENDING`) và đơn chuyển thiếu (`NEEDS_REVIEW`) cũng được tính như vậy. (đã sửa) Show hoãn sang ngày khác khi cổng đã mở: vé đã quét trước giờ mới hơn 12 tiếng được quét lại. (đã sửa 02/01/2027) Email gửi chậm vẫn ghi đúng giờ của lần đổi đó, và không gửi nữa nếu show hoặc đơn đã bị huỷ | Đơn đã `EXPIRED` mà khách chuyển tiền sau khi show đổi giờ thì không có email báo đổi; email vé ghi giờ mới |
| 50 | Đổi giá hạng vé khi show đang bán | ✅ Từ lúc gửi duyệt, organizer nhận 409; chỉ admin đổi được bằng `PATCH /admin/ticket-categories/{id}`, có ghi nhật ký. Vé đã bán giữ giá cũ. Khách đang giữ ghế sẽ thấy giá mới lúc thanh toán (`total` khác `estimated_total`) | — |
| 51 | Xoá show đã có đơn `PAID` | ✅ 409 `SHOW_HAS_SALES` | — |
| 52 | Xoá show của sự kiện đã publish | ✅ 409, theo cùng quy tắc với việc thêm show | — |
| 53 | Huỷ một show đã bán vé (ví dụ ca sĩ ốm) | ✅ `POST /admin/shows/{id}/cancel`, trong một transaction: đơn có tiền thành `NEEDS_REFUND` và khách nhận email `MoneyToReturn`, đơn chưa có tiền thành `EXPIRED`, khách mời nhận email `ShowCancelled`. Tiền tới sau đó đều thành `NEEDS_REFUND`. (đã sửa) Khách checkout đúng lúc đó thì nhận 409 `SHOW_CANCELLED`, hoặc đơn vừa tạo thành `EXPIRED`. (đã sửa) Đơn vừa trả tiền mà chưa có vé vẫn được phát vé, hiện là đã huỷ và không gửi email, nên `check.sql` không báo động giả. Huỷ cả sự kiện là huỷ từng show | — |
| 54 | Xem doanh thu show của mình, hoặc admin xem doanh thu bất kỳ | ✅ Chỉ tính đơn `PAID`, theo giá đã chốt lúc bán | — |
| 55 | Xem doanh thu show của người khác | ✅ 404 | — |
| 164 | Organizer tắt phòng chờ khi khách đang xếp hàng | ✅ (đã sửa 25/12/2026) Đã mở bán thì ai đang chờ được vào chọn ghế ngay ở lượt hỏi kế tiếp. Trước đó họ vẫn chờ tới lượt, còn người mới tới thì vào thẳng | — |
| 166 | Organizer thêm suất diễn, mất mạng nên không thấy câu trả lời, bấm lại | ✅ (đã sửa 25/12/2026) 409 `SHOW_EXISTS`: một sự kiện không có hai suất cùng địa điểm, cùng giờ. Trước đó ra hai suất giống nhau. (đã sửa 27/12/2026) Organizer hoặc admin đổi giờ cho trùng một suất khác cũng vậy, trừ khi suất kia đã huỷ | — |

## 5. Admin: venue, duyệt sự kiện, role

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 56 | Tạo venue | ✅ Sinh ghế theo đúng thứ tự khai báo | — |
| 57 | Tên khu hoặc tên hàng bị trùng, hàng có hơn 500 ghế | ✅ 422 | — |
| 58 | Venue rất lớn (100 khu × 200 hàng × 500 ghế = 10 triệu ghế) | ✅ (đã sửa) Tổng số ghế tối đa 100.000, vượt thì 422 | — |
| 59 | Venue nhập sai, hoặc tạo trùng do gửi lại | ✅ (đã sửa) `DELETE /admin/venues/{id}` xoá venue chưa có show nào dùng, rồi tạo lại cho đúng. Venue đã có show thì 409 | — |
| 60 | Duyệt hoặc từ chối sự kiện | ✅ Chỉ khi đang `PENDING_REVIEW`, nếu không thì 409. Từ chối bắt buộc có lý do | — |
| 61 | Hai admin cùng duyệt một sự kiện | ✅ UPDATE có điều kiện nên chỉ một người thành công | — |
| 62 | Duyệt sự kiện có show đã qua giờ diễn trong lúc chờ duyệt | ✅ Mọi show đều đã qua thì 409, admin từ chối để organizer sửa. Còn show ở tương lai thì duyệt được, show đã qua tự ẩn | — |

## 6. Giữ ghế (`POST /holds`)

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 63 | Giữ 1–8 ghế còn trống | ✅ 201, giữ trong 10 phút | — |
| 64 | Hai người cùng giữ một ghế cùng lúc | ✅ Chỉ một người được (đã test 100 request × 50 vòng). Người kia nhận 409 `SEAT_UNAVAILABLE` kèm danh sách ghế | — |
| 65 | Giữ 3 ghế nhưng 1 ghế đã có người lấy | ✅ Không giữ ghế nào (tất cả hoặc không có gì) | — |
| 66 | Hai người giữ nhiều ghế chồng nhau | ✅ Không bị deadlock, vì ghế luôn được khoá theo thứ tự | — |
| 67 | Ghế không thuộc show, trùng ghế trong danh sách, 0 ghế hoặc hơn 8 ghế | ✅ 422 | — |
| 68 | Show chưa publish hoặc không tồn tại | ✅ 404 | — |
| 69 | Show đã bắt đầu | ✅ 409 | — |
| 70 | Đang có lượt giữ `HELD` hoặc `PAYING` cho cùng show | ✅ 409 `ACTIVE_HOLD_EXISTS` kèm `hold_id` | — |
| 71 | Lượt giữ cũ của chính mình đã quá hạn nhưng worker chưa dọn | ✅ Hết hạn ngay trong request, khách giữ ghế tiếp được | — |
| 72 | Đã mua 6 vé rồi giữ thêm 3 | ✅ 422 `PURCHASE_LIMIT_EXCEEDED`, `remaining: 2` | — |
| 73 | Hai tab giữ ghế cho cùng show cùng lúc | ✅ Khoá theo cặp (khách, show) nên request sau chờ request trước | — |
| 74 | Mạng chập, app gửi lại cùng `Idempotency-Key` | ✅ Trả lại đúng lượt giữ đã tạo | — |
| 75 | Cùng một key gửi cùng lúc cho hai show khác nhau | ✅ 422, lỗi chỉ vào header `Idempotency-Key` | — |
| 76 | Dùng lại key cũ cho **show khác hoặc ghế khác**, gửi lần lượt | ✅ 422, lỗi chỉ vào header `Idempotency-Key`. Cùng ghế nhưng khác thứ tự vẫn trả lượt giữ cũ. `POST /orders` cũng vậy với `hold_id` khác | — |
| 77 | Thiếu header `Idempotency-Key` | ✅ 422 | — |
| 78 | Bỏ ghế đang giữ (`DELETE /holds/{id}`) | ✅ 204, ghế mở bán lại ngay | — |
| 79 | Bỏ ghế khi đã checkout (`PAYING`) | ✅ 409 `HOLD_NOT_ACTIVE` | — |
| 80 | Đã checkout rồi muốn đổi ghế | ✅ `POST /orders/{id}/cancel` đưa đơn `PENDING` về `EXPIRED` (hoặc `NEEDS_REVIEW` nếu đã nhận một phần tiền), ghế trống lại ngay. Tiền tới sau đi theo luồng chuyển khoản muộn | — |
| 81 | Xem lượt giữ đã quá hạn | ✅ Hiện `EXPIRED` ngay, không đợi worker dọn | — |
| 82 | Xem hoặc bỏ lượt giữ của người khác | ✅ 404 | — |
| 83 | ⚠️ Bot hoặc nhiều tài khoản giữ hết ghế rồi bỏ đó (giữ chỗ để đầu cơ) | Mỗi tài khoản giữ được 8 ghế trong 10 phút, tối đa 10 lần giữ mỗi phút. (đã sửa) Giữ trọn 3 lượt trong một giờ mà không trả tiền thì phải chờ 15 phút mới giữ tiếp được ghế của show đó; trước đó một tài khoản giữ lại ngay được, mãi mãi. Tính theo thời gian giữ, nên khách bỏ ghế để chọn ghế khác không bị phạt, còn bỏ ngay trước khi hết hạn vẫn bị tính. Show bật hàng chờ ảo chỉ cho vào theo tốc độ cố định. Mỗi IP đăng ký được tối đa 30 tài khoản mỗi giờ, mỗi lần phải qua CAPTCHA, và phải xác minh email trước khi giữ ghế. Tạo hàng loạt tài khoản giờ tốn công hơn nhiều, nhưng người thật dùng nhiều tài khoản vẫn lách được | Dùng CAPTCHA cả ở cửa hàng chờ của show lớn (roadmap 8.5) |
| 84 | ⚠️ Một người dùng nhiều tài khoản để vượt giới hạn 8 vé | Không chặn được | Xác minh số điện thoại, hoặc giới hạn theo thẻ hay tài khoản ngân hàng |

## 7. Tạo đơn (`POST /orders`)

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 85 | Tạo đơn từ lượt giữ `HELD` | ✅ Lượt giữ chuyển sang `PAYING`, khách có 5 phút. Giá được chốt, trả về mã `EVH…` và QR | — |
| 86 | Bấm "Thanh toán" hai lần với cùng key | ✅ Trả lại đúng đơn đã tạo | — |
| 87 | Bấm hai lần với key khác nhau | ✅ Lần sau nhận 409 `ORDER_ALREADY_EXISTS` kèm `order_id` | — |
| 88 | Lượt giữ đã quá hạn | ✅ 410 `HOLD_EXPIRED` | — |
| 89 | Lượt giữ đã bị bỏ | ✅ 409 `HOLD_NOT_ACTIVE` | — |
| 90 | Tạo đơn đúng lúc worker đang cho lượt giữ hết hạn | ✅ UPDATE có điều kiện nên chỉ một bên thắng | — |
| 91 | Lượt giữ của người khác | ✅ 404 | — |
| 92 | Mã thanh toán sinh ra bị trùng | ✅ Thử lại tối đa 5 lần. Xác suất trùng gần như bằng 0 (32^7 ≈ 34 tỷ mã) | — |
| 93 | Show sắp diễn: giữ ghế lúc 19:55, thanh toán lúc 20:03 cho show 20:00 | ✅ (đã sửa) `POST /orders` trả 409 `INVALID_STATE` khi show đã bắt đầu. Ghế được giữ tới khi lượt giữ hết hạn | — |
| 94 | `vietqr.app` bị lỗi | ✅ API tự sinh chuỗi VietQR trong `payment.qr_content`, frontend tự vẽ. `qr_url` đã bỏ | — |
| 95 | ⚠️ Cấu hình sai `BANK_ACCOUNT_NUMBER`, `BANK_CODE` hoặc `BANK_BIN` | Khách chuyển nhầm tài khoản và **mất tiền thật**. Code chỉ kiểm tra biến có giá trị hay không. Tài khoản BIDV cá nhân chỉ báo biến động số dư qua tài khoản ảo (VA) (đã thử ở Test mode), nên nếu điền số tài khoản chính thì khách vẫn chuyển được tiền nhưng đơn không bao giờ được xác nhận. Nếu SePay có báo giao dịch, chỉ là cho số tài khoản khác, thì tiền được giữ lại và có báo lỗi (#108) | Với BIDV, điền **số VA** vào `BANK_ACCOUNT_NUMBER`. Kiểm tra bằng một giao dịch thật 1.000 đ trước khi mở bán, xem tên người nhận trong app ngân hàng |

## 8. Webhook SePay (`POST /payments/sepay/webhook`)

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 96 | Webhook hợp lệ | ✅ Trả `{"success": true}` (đã test thật) | — |
| 97 | Sai chữ ký, thiếu header, chữ ký quá 5 phút, hoặc timestamp dài hàng trăm chữ số | ✅ (đã sửa) 401 `INVALID_SIGNATURE`, ở cả webhook của SePay và của Resend. Trước đó, timestamp từ 309 chữ số gây lỗi 500 mà người gửi không cần khoá | — |
| 98 | `SEPAY_WEBHOOK_SECRET` để trống | ✅ Từ chối mọi webhook. Ở production thì app không khởi động | — |
| 99 | Đổi secret trên SePay nhưng quên sửa `.env` | ✅ Mọi webhook bị 401, SePay gửi lại tối đa 7 lần rồi bỏ. Đối soát vẫn tìm ra tiền nếu có token, chậm nhiều nhất khoảng 6 phút. (đã sửa) Worker báo qua Sentry khi ba giao dịch gần nhất đều không có webhook; trước đó không gì báo | — |
| 100 | ⚠️ Đồng hồ server lệch quá 5 phút | Mọi webhook bị 401 | Bật đồng bộ giờ NTP trên server |
| 101 | SePay gửi lại cùng một giao dịch, kể cả 20 lần | ✅ Chỉ xử lý một lần nhờ unique key, vẫn trả 200 | — |
| 102 | Giao dịch tiền ra (`transferType: out`) | ✅ Bỏ qua, trả 200 | — |
| 103 | Body không phải JSON hoặc thiếu trường | ✅ 422 | — |
| 104 | DB lỗi giữa chừng | ✅ Không ghi gì. Trả 503 kèm `Retry-After` khi DB bận hoặc mất kết nối (#157), lỗi khác thì 500. SePay gửi lại và xử lý bình thường | — |
| 105 | Mã thanh toán viết thường trong nội dung | ✅ Chuyển thành chữ hoa trước khi tìm | — |
| 106 | Ngân hàng chèn dấu cách hoặc gạch ngang, hoặc khách gõ `EVH ABC 1234` | ✅ (đã sửa) Tìm mã trong nội dung gốc trước. Không thấy thì bỏ mọi ký tự không phải chữ và số rồi tìm lại. Áp dụng cho cả webhook và đối soát | — |
| 107 | Khách gõ sai mã, ví dụ `0` thay cho `O` | ✅ `UNMATCHED`. Admin gắn giao dịch vào đúng đơn, xem #134 | — |
| 108 | Webhook SePay đặt "Tất cả tài khoản" và tiền vào một tài khoản khác | ✅ (đã sửa) Chỉ nhận giao dịch khi `BANK_ACCOUNT_NUMBER` trùng `accountNumber` (tài khoản chính) hoặc `subAccount` (VA). Giao dịch khác bị bỏ qua, ghi log và vẫn trả 200. (đã sửa) Nhưng nếu nội dung có mã của một đơn thì có thể `BANK_ACCOUNT_NUMBER` đang sai: giao dịch được lưu thành `UNMATCHED`, báo lỗi lên Sentry, và admin gắn vào đơn được. Sửa cấu hình rồi khởi động lại thì lượt quét đầu tiên tự ghi nhận các giao dịch đó. Đối soát qua API v2 dùng cùng luật: so với `account_number` và `va` của từng giao dịch. **Chưa kiểm chứng** `va` của API v2 có trùng số VA in trên QR không (cần token) | — |
| 109 | App, tunnel hoặc server sập khi SePay gọi | SePay gửi lại (nếu đã bật). Nếu vẫn hỏng thì đối soát bù (cần token) | Ở dev không có token, nên đơn sẽ hết hạn rồi đi theo luồng chuyển khoản muộn |

## 9. Xác nhận thanh toán (`confirm_payment`): các tình huống về tiền

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 110 | Đúng số tiền, trong thời hạn | ✅ `PAID`, ghế chuyển sang `SOLD`, vé được phát (đã test thật) | — |
| 111 | Chuyển thiếu | ✅ (đã sửa) `UNDERPAID`: đơn vẫn `PENDING`, ghế vẫn giữ tới hạn thường lệ. `GET /orders/{id}` và QR chỉ đòi phần còn thiếu. Hết hạn mà vẫn thiếu thì `NEEDS_REVIEW`, nhả ghế, admin hoàn `amount_received` | — |
| 112 | Chuyển dư, ví dụ gõ 100.000 thay vì 10.000 | ✅ (đã sửa) Đơn `PAID`, vé được phát. Giao dịch bị gắn cờ `OVERPAID`, `refund_amount` chỉ là phần dư. Nếu sau đó show bị huỷ, đơn chỉ còn hoàn đúng tổng đơn, vì phần dư đã trả theo giao dịch | — |
| 113 | Chuyển thiếu rồi chuyển thêm phần còn lại | ✅ (đã sửa) Tiền cộng dồn theo đơn, đủ thì `PAID`. Dư thì lần chuyển vượt mức bị gắn cờ `OVERPAID` | — |
| 114 | Chuyển hai lần cho đơn đã `PAID` | ✅ Lần 2 bị `DUPLICATE_PAYMENT` và gắn cờ (đã test thật) | — |
| 115 | Chuyển muộn: đơn đã hết hạn, ghế còn trống và chưa vượt giới hạn | ✅ Bán lại đúng các ghế đó, đơn thành `PAID` (`LATE_CONFIRMED`). (đã sửa 02/01/2027) Lượt giữ đã quá hạn không chặn ghế và không tính vào giới hạn, kể cả khi worker chưa dọn hoặc đang dừng | — |
| 116 | Chuyển muộn nhưng ghế đã có người mua | ✅ `NEEDS_REFUND`, gắn cờ | — |
| 117 | Chuyển muộn khi khách đã mua thêm vé, vượt giới hạn 8 | ✅ `NEEDS_REFUND` | — |
| 118 | Chuyển muộn trong lúc khách đang giữ ghế mới cho cùng show | ✅ Dùng chung khoá theo cặp (khách, show) nên không vượt giới hạn | — |
| 119 | Webhook và đối soát cùng xác nhận một đơn | ✅ Khoá dòng đơn hàng nên chỉ một bên ghi | — |
| 120 | Chuyển muộn **sau khi show đã diễn** | ✅ (đã sửa) Đơn đã hết hạn mà tiền về sau giờ diễn thì `NEEDS_REFUND`, không bán ghế. Đơn còn `PENDING` (khách trả trong hạn) vẫn được bán dù show vừa bắt đầu, vì ghế đang giữ cho khách. Nhờ #93, trường hợp này trễ tối đa khoảng 11 phút | — |
| 121 | Khách không được báo khi đơn rơi vào `NEEDS_REVIEW`, `NEEDS_REFUND` hoặc `EXPIRED` | ✅ (đã sửa) Mỗi khoản tiền phải trả lại có một sự kiện outbox `MoneyToReturn` và một email báo số tiền. Áp dụng cho đơn hết hạn mà thiếu, đơn khách tự huỷ khi mới trả một phần, tiền trễ mà thiếu, tiền trễ không bán được, chuyển trùng, chuyển thừa, show bị huỷ và đơn bị admin huỷ. Đơn `EXPIRED` chưa nhận đồng nào thì không gửi | — |

## 10. Đối soát (`reconcile_payments`, chạy mỗi 60 giây)

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 122 | Webhook bị mất nhưng SePay có giao dịch | ✅ Đối soát tìm thấy và xác nhận đơn (cần token) | — |
| 123 | Ngân hàng báo chậm | ✅ Gia hạn 3 lần × 2 phút. (đã sửa) Hạn trả tiền mà khách thấy thì không đổi, nên tải lại trang cũng không hiện lại mã QR | — |
| 124 | Sau 3 lần gia hạn vẫn chưa có tiền | ✅ Đơn `EXPIRED`, nhả ghế | — |
| 125 | Không có `SEPAY_API_TOKEN` (môi trường dev) | ✅ Chỉ gia hạn rồi cho hết hạn, ghi cảnh báo vào log | — |
| 126 | Đối soát tìm thấy nhiều giao dịch cho cùng một mã | ✅ Ghi nhận tất cả: giao dịch đầu thanh toán đơn, các giao dịch sau được gắn cờ | — |
| 127 | API SePay lỗi, timeout hoặc token sai hay bị thu hồi | ✅ (đã sửa) Ghi lỗi vào log và coi như chưa thấy giao dịch. Hold vẫn dùng hết 3 lần gia hạn rồi hết hạn, ghế được nhả. Câu trả lời lạ (`meta` là `null`, giao dịch là `null`, `has_more` mãi là `true`) cũng vậy. Nếu chỉ là `null`, các giao dịch khác trong câu trả lời vẫn được ghi. Tiền về sau đó đi theo luồng chuyển khoản muộn. Nếu webhook **cũng** mất, `sweep_transfers` (worker chạy mỗi 10 phút) ghi nhận giao dịch khi API chạy lại, kể cả khi đơn đã hết hạn. (đã sửa) Mỗi lượt quét nhìn lại tới 2 giờ trước lượt gần nhất chạy trọn, nên API lỗi bao lâu cũng không sót; trước đó chỉ nhìn lại 2 giờ. Trang nào tải xong thì ghi ngay, nên lỗi giữa chừng không làm mất các trang trước. Một giao dịch không lưu được không làm dừng các giao dịch và các đơn khác, và lượt quét sau thử lại, dù nó cũ bao lâu | Worker vừa khởi động thì nhìn lại 48 giờ. Worker ngừng lâu hơn thì chạy tay `sweep_transfers(hours=...)`. Cảnh báo khi API lỗi nhiều lần liên tiếp thuộc bước 5.5 của roadmap |
| 128 | Nhiều giao dịch trong khoảng thời gian tra cứu | ✅ (đã sửa) Gọi API v2 với `per_page=100`, tăng `page` tới khi `meta.pagination.has_more` là `false`, nghỉ 0,4 giây sau mỗi trang vì v2 cho tối đa 3 request mỗi giây. Đối soát và lượt quét dùng chung nhịp này | — |
| 129 | Mã giao dịch của webhook khác mã giao dịch của API | ✅ (đã sửa) Đã chống trùng theo mã ngân hàng: `referenceCode` của webhook và `reference_number` của API được lưu vào `bank_reference`, và unique index trên `(provider, bank_reference, amount)` bỏ qua lần ghi thứ hai. Trước khi sửa, một lần chuyển nửa tiền bị cộng hai lần và đơn thành `PAID`. (đã sửa) Ngân hàng dùng lại một mã cho hai lần chuyển cùng số tiền, của hai đơn khác nhau: lần sau được lưu thành `UNMATCHED` cho admin, không còn bị bỏ như bản lặp. (đã sửa 02/01/2027) Cả hai lần đều không ghi mã đơn nào thì so nội dung, khác nhau thì lần sau cũng được lưu như vậy | ⚠️ Chờ kiểm chứng bằng tiền thật ở bước 7.1 của roadmap rằng hai mã này giống nhau |
| 130 | Nhiều worker chạy cùng lúc | ✅ Mọi lệnh ghi đều có điều kiện | — |

## 11. Admin xử lý đơn và giao dịch bị gắn cờ

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 131 | Xem đơn `NEEDS_REVIEW` hoặc `NEEDS_REFUND`, kèm `amount_received` | ✅ (đã test thật). (đã sửa) Tìm được đơn ở mọi trạng thái theo mã `EVH…` hoặc email của khách: `GET /admin/orders?reference=&email=&status=`. Tìm user theo email: `GET /admin/users?email=` | — |
| 132 | Hoàn tiền, hoặc đóng đơn kèm ghi chú | ✅ Xử lý lần 2 nhận 409. (đã sửa) Hoàn tiền thì khách nhận email `OrderRefunded`. (đã sửa) Khách đã trả tiền xin huỷ vì mua hai lần hoặc nhầm ngày: `POST /admin/orders/{id}/cancel` xoá vé, mở bán lại ghế và chuyển đơn sang `NEEDS_REFUND`; đơn có vé đã quét thì 409. Mọi thao tác của admin được ghi vào `admin_actions` kèm người làm, xem qua `GET /admin/actions?target_id=` | — |
| 133 | Xem và đóng giao dịch `UNMATCHED` hoặc `DUPLICATE_PAYMENT` | ✅ (đã test thật). (đã sửa) Chỉ giao dịch bị gắn cờ mới có `refund_amount`. Với `?flagged=false`, giao dịch bình thường mang `null` thay vì số tiền | — |
| 134 | **Khách gõ sai mã, admin biết đơn nào là đúng** | ✅ (đã sửa) `POST /admin/payments/{id}/apply {order_id, note}` gắn giao dịch `UNMATCHED` vào đơn rồi xử lý như webhook: đủ tiền thì `PAID` và phát vé, dư thì `OVERPAID`, đơn đã hết hạn thì đi theo luồng chuyển muộn. Hai admin cùng gắn thì chỉ một người thành công. Ghi chú lúc gắn được giữ lại: khi đóng giao dịch sau đó, ghi chú mới được nối xuống dòng | — |
| 135 | Khách chuyển thiếu 1.000 đ, admin muốn chấp nhận | ✅ `POST /admin/orders/{id}/accept` bán lại đúng ghế cũ và phát vé. Ghế đã mất, show đã diễn hoặc khách vượt 8 vé thì 409, đơn vẫn chờ hoàn tiền | — |
| 136 | ⚠️ Hoàn tiền | Chỉ ghi trạng thái. Admin phải tự chuyển khoản. Khách nhận email `MoneyToReturn` đề nghị trả lời kèm số tài khoản; hệ thống không lưu số tài khoản | SePay chỉ đọc giao dịch tiền vào, không chuyển tiền ra. Muốn tự động cần cổng thanh toán có API hoàn tiền. Lưu số tài khoản trong hệ thống (roadmap 3.8) phải hỏi luật trước |

## 12. Phát vé và gửi email (outbox)

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 137 | Đơn vừa `PAID` | ✅ Vé được phát trong khoảng 2 giây, email có QR theo sau | — |
| 138 | Worker sập giữa chừng khi phát vé | ✅ Chạy lại không tạo trùng vé | — |
| 139 | SMTP lỗi | ✅ Thử lại sau 2, 4, … 2.048 giây, rồi mỗi giờ một lần: tổng 15 lần trong khoảng 4 giờ, đủ qua một sự cố dài của nhà cung cấp. Sau đó đánh dấu `failed_at` | — |
| 140 | ⚠️ Email thất bại vĩnh viễn (`failed_at`) | Admin xem được ở `GET /admin/outbox` kèm `last_error` (đã bỏ địa chỉ email của khách), và gửi lại bằng `POST /admin/outbox/{id}/retry`. Khách tự bấm gửi lại vé được, và vẫn xem vé trong `/me/tickets`. Mỗi lần gửi hỏng là một lỗi trên Sentry, nên lần đầu có email cho người trực; nhưng chưa có cảnh báo riêng khi bỏ cuộc hẳn | Cảnh báo theo `outbox_failed`, cần Grafana (roadmap 5.4, 5.5) |
| 141 | Worker sập sau khi gửi email nhưng trước khi lưu | ✅ (đã sửa) Email được gửi lại sau 5 phút, mang cùng header `Resend-Idempotency-Key: outbox-<id sự kiện>`, nên Resend bỏ bản trùng trong 24 giờ. Email có link mang token (đặt lại mật khẩu, xác minh email, đổi email) dùng `outbox-<id>-<lần thử>` vì mỗi lần có token mới | Chưa kiểm chứng với Resend thật (bước 3.2, staging). Mailpit ở dev bỏ qua header này |
| 142 | Email bị trả về (sai địa chỉ, hộp thư đầy) | ✅ (đã sửa) Webhook `POST /webhooks/resend` (chữ ký Svix) ghi `users.email_undeliverable_at` khi gặp bounce `Permanent`, `email.complained` hoặc `email.suppressed`. `GET /me` trả `email_undeliverable: true` để frontend nhắc khách đổi email (`POST /me/email`, xác nhận xong thì cờ này được xoá) và xem vé trong ứng dụng. Hộp thư đầy (bounce `Temporary`) thì bỏ qua, vì lần sau có thể gửi được | Đã kiểm chứng với Resend thật ở staging (24/12/2026): `GET /me` trả `true` 8 giây sau khi gửi tới `bounced@resend.dev` |
| 165 | Khách trả lời email của hệ thống, ví dụ gửi số tài khoản để nhận tiền hoàn | ✅ (đã sửa 25/12/2026) `Reply-To` là `SUPPORT_EMAIL`, một hộp thư có người đọc; chân trang web cũng ghi địa chỉ này. Production thiếu biến này thì không khởi động. Trước đó email bảo khách trả lời, mà tên miền gửi không nhận thư: khách nhận thư báo lỗi, admin không biết gì | Staging chạy được khi thiếu, vì không có khách thật |
| 143 | **Worker không chạy** | ✅ (đã sửa) Người trực nhận email sau khoảng 6 phút (thử ở staging ngày 24/12/2026): đối soát gửi nhịp tim cho Sentry mỗi lần chạy, và Sentry báo khi lỡ 2 nhịp ([roadmap 5.3](roadmap.md#53-kiểm-tra-từ-bên-ngoài)). Worker bị treo thì tự chạy lại: một lượt quá 5 phút (email và quét bù giao dịch: 1 giờ) bị bỏ, và nếu không việc nào chạy được trong 60 giây thì cả tiến trình thoát để Docker bật lại. Trong lúc worker ngừng, đơn `PAID` chưa có vé và email, còn đơn `PAYING` không hết hạn nên ghế của chúng không được nhả. Ghế mới giữ mà chưa thanh toán thì vẫn bán lại được khi quá hạn (#31). Worker chạy lại thì tự làm bù | Cách xử lý: [roadmap D.2](roadmap.md#d2-worker-ngừng-chạy) |

## 13. Xem đơn và vé của khách

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 144 | Xem đơn hoặc vé của mình | ✅ Phân trang. Hiện vé của đơn `PAID`, và vé của show đã huỷ kèm `cancelled_at` | — |
| 145 | Xem đơn của người khác | ✅ 404 | — |
| 146 | Đơn `PAID` nhưng chưa có vé (worker chậm) | ✅ `tickets: []`, frontend nên tải lại sau vài giây | — |

## 14. Soát vé (`POST /check-ins`)

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 147 | Quét vé hợp lệ | ✅ `valid: true` kèm ghế và hạng vé. (đã sửa) Lưu cả người quét. Chỉ quét được từ 6 giờ trước tới 12 giờ sau giờ diễn: ngoài khoảng đó nhận `TOO_EARLY` hoặc `TOO_LATE` và vé vẫn chưa bị dùng, nên thử máy quét bằng vé thật trước ngày diễn không làm khách bị chặn ở cổng | — |
| 148 | Quét lại vé đã vào | ✅ `valid: false`, `ALREADY_CHECKED_IN`, kèm giờ vào lần đầu. Quét nhầm thì organizer (không phải nhân viên cổng) hoàn tác bằng `POST /check-ins/undo`, có ghi lại ai hoàn tác và lượt quét nào | — |
| 149 | Hai cổng quét cùng một vé cùng lúc | ✅ Chỉ một cổng nhận `valid: true` | — |
| 150 | Mã vé không tồn tại | ✅ 404 | — |
| 151 | Vé của sự kiện organizer khác | ✅ 403 | — |
| 152 | Vé show thứ Sáu đem đi quét ở show thứ Bảy (cùng sự kiện) | ✅ (đã sửa) Cổng bắt buộc gửi `show_id`. Vé của show khác nhận `valid: false`, `WRONG_SHOW` và vẫn chưa bị dùng | — |
| 153 | ⚠️ Khách chụp màn hình vé gửi người khác | Ai quét trước thì vào trước, người sau bị từ chối | Mã QR đổi theo thời gian, hoặc kiểm tra giấy tờ tuỳ thân |
| 154 | Nhân viên soát vé phải đăng nhập bằng tài khoản organizer | ✅ Organizer thêm email nhân viên bằng `POST /events/{id}/staff`. Nhân viên dùng tài khoản của mình, chỉ soát được vé của sự kiện đó, không thấy doanh thu; gỡ khỏi danh sách là mất quyền ngay | — |
| 155 | ⚠️ Cổng soát vé mất mạng | Không soát được vé | Ứng dụng soát vé tải trước danh sách mã, đồng bộ lại sau |

## 15. Hạ tầng

| # | Tình huống | Code hiện tại | Hướng giải quyết |
|---|---|---|---|
| 156 | Lỗi không lường trước | ✅ 500 `INTERNAL_ERROR`, không lộ chi tiết, traceback nằm trong log. (đã sửa) Có header CORS, nên frontend đọc được mã lỗi và mã request thay vì chỉ thấy lỗi mạng | — |
| 157 | DB hoặc Redis sập | ✅ DB sập thì `/health/ready` trả 503. (đã sửa) Request cần DB cũng nhận 503 kèm `Retry-After`, trước đó là 500; DB treo thì chờ tối đa khoảng 17 giây, trước đó không có giới hạn. Redis sập thì trả 200 `degraded` (#158) | — |
| 158 | Redis sập | ✅ Cache và giới hạn tần suất bị bỏ qua, hàng chờ ảo trả 503. `/health/ready` vẫn trả 200 với `"status": "degraded"`, để bộ cân bằng tải không ngắt mọi bản API cùng lúc. (đã sửa) Redis treo thì mỗi lệnh chờ tối đa 1 giây, và giữ ghế, vào hàng chờ không giữ kết nối DB trong lúc chờ, nên webhook thanh toán vẫn có kết nối | — |
| 159 | Thiếu `JWT_SECRET`, hoặc production thiếu cấu hình SePay | ✅ App không khởi động | — |

---

## Thứ tự đề xuất để xử lý các mục ⚠️

**Ảnh hưởng tới tiền hoặc vé, nên làm trước:**
1. ~~**#127:** API SePay lỗi khiến ghế bị giữ vô thời hạn.~~ Đã sửa.
2. ~~**#152:** Vé show này soát được ở show khác cùng sự kiện.~~ Đã sửa.
3. ~~**#112, #113:** Chuyển dư mất ghế, chuyển bù phải hoàn hai lần.~~ Đã sửa.
4. ~~**#134:** Admin không gắn được giao dịch sai mã vào đơn.~~ Đã sửa.
5. ~~**#120, #93:** Bán vé cho show đã diễn.~~ Đã sửa.
6. ~~**#108:** Không kiểm tra tài khoản nhận tiền.~~ Đã sửa.
7. ~~**#106:** Ngân hàng chèn dấu cách vào mã thanh toán.~~ Đã sửa.

**Trải nghiệm người dùng:** ~~#80 (đổi ghế sau khi checkout)~~ đã sửa, ~~#121 (báo khách khi đơn có vấn đề)~~ đã sửa, ~~#24 (đổi role làm mất quyền xem vé)~~ đã sửa, ~~#143 (worker không có giám sát)~~ đã sửa, #140 (email bỏ cuộc chưa có cảnh báo riêng).

**Bảo mật và vận hành:** ~~#17 (thu hồi token)~~ đã sửa, #83 (bot giữ chỗ: còn CAPTCHA ở cửa hàng chờ), ~~#43 (giới hạn kích thước body)~~ đã sửa.
