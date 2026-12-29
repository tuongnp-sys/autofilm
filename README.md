# AutoFilm

Xưởng làm video tự động chạy trên máy local, dùng tài nguyên miễn phí. Xem lộ trình trong `PLAN.md`.

## Cài đặt

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-factory.txt
Copy-Item .env.example .env
```

Cần có FFmpeg. Nên điền `GEMINI_API_KEY` hoặc `GROQ_API_KEY` trong `.env` để AI chọn đoạn và dịch tốt hơn.
Khi chưa có khóa AI, bản dịch tiếng Việt được tạo ngay trên máy bằng mô hình NLLB (tải khoảng 600 MB ở lần chạy đầu).

## Video luyện nghe–nói tiếng Anh

Nội dung được tổ chức theo **Film → Tập → Phần**. Mỗi film có mã và thư mục riêng.

```powershell
.\.venv\Scripts\python.exe -m autofilm doctor
.\.venv\Scripts\python.exe -m autofilm search "english conversation"
.\.venv\Scripts\python.exe -m autofilm film new "Let's Learn English"
.\.venv\Scripts\python.exe -m autofilm english "https://www.youtube.com/watch?v=..." --film lets-learn-english --full --require-cc
.\.venv\Scripts\python.exe -m autofilm english "D:\audio\bai-nghe.mp3" --film lets-learn-english --title "Bài nghe thêm" --level B1
.\.venv\Scripts\python.exe -m autofilm film list
.\.venv\Scripts\python.exe -m autofilm film edit lets-learn-english --title "Tên mới"
```

Nếu bỏ `--film`, nguồn đó sẽ thành một mục riêng trong danh mục. Nguồn có thể là link video, file video hoặc file âm thanh (.mp3, .m4a, .wav…).

Tùy chọn hay dùng: `--full` (chia toàn bộ nguồn thành các phần liên tiếp), `--clips 3` (chọn 3 phần hay nhất), `--episode 2`, `--level A2`, `--scale 0.5` (xem thử nhanh), `--from-step plan`, `--publish`.

Dùng `--pause-for-review` để dừng lại sửa `03_plan.json`, rồi chạy tiếp:

```powershell
.\.venv\Scripts\python.exe -m autofilm english --job-id <episode_id>
```

Mỗi phần nằm trong `workspace/films/<film_id>/<episode_id>/parts/<part_id>/`:
`video.mp4` (hình và giọng gốc), `poster.jpg`, `listen.mp3`, `shadow.mp3`, `script.txt`, `en.vtt`, `bilingual.vtt`, `lesson.json`.
Nguồn âm thanh không có `video.mp4` và `poster.jpg`. Trình phát trên máy dùng file đã lưu nên học được cả khi không có mạng.

## Bài học theo cảnh (5 bước)

```powershell
.\.venv\Scripts\python.exe -m autofilm english "https://www.youtube.com/watch?v=..." --film <film_id> --guided --pause-for-review
```

`--guided` cần `GEMINI_API_KEY` hoặc `GROQ_API_KEY`. Mỗi cảnh có lời thoại tách theo người nói, bản dịch theo ngữ cảnh và mẹo phát âm.
Người nói được nhận diện bằng cách nhóm giọng ngay trên máy (mô hình WeSpeaker, CC BY 4.0, tự tải ở lần chạy đầu) rồi nhờ AI đặt tên.
Nên xem lại `speaker`, `en`, `vi` trong `03_plan.json` trước khi chạy tiếp. Nếu AI hết lượt giữa chừng, chạy lại `--from-step plan` để làm tiếp phần còn dở.

Trình phát dẫn qua 5 bước: **Nghe nhìn → Hiểu → Nói theo → Nhập vai → Tự nói**. Tiến độ và câu đã lưu được giữ trên chính thiết bị đang học.

## Trình phát bài học

```powershell
.\.venv\Scripts\python.exe -m autofilm studio
.\.venv\Scripts\python.exe -m autofilm publish <film_id hoặc episode_id>
.\.venv\Scripts\python.exe -m autofilm unpublish <film_id, episode_id hoặc lesson_id>
```

`studio` mở danh mục trên máy, nơi người học tìm theo tên, loại (Film, Video, MP3) và level. `publish` đưa film lên Neon để xem trên Vercel.
Bài YouTube trên web nhúng đúng đoạn video gốc và chỉ lưu thông tin bài cùng hai file audio; thêm `--no-audio` để bỏ audio và chế độ chỉ nghe.
Trước khi đưa lên, `publish` báo Neon đã dùng bao nhiêu trên 1 GB miễn phí. Lệnh sẽ hỏi lại nếu bài có video riêng (không có link YouTube) hoặc sắp vượt mức; thêm `--yes` để bỏ qua câu hỏi.

## Xem offline trên iPhone

Mở một film trong `studio`, chọn **Xuất cho iPhone**, hoặc dùng lệnh:

```powershell
.\.venv\Scripts\python.exe -m autofilm export <film_id> --episodes 1-5,8 --quality 480
.\.venv\Scripts\python.exe -m autofilm export <film_id> --audio-only
```

File `.zip` được tạo trong `workspace/exports`. Chép file sang ứng dụng Tệp trên iPhone (iCloud Drive, Google Drive hoặc cáp).
Trên iPhone, mở trang Vercel bằng Safari, chọn **Thêm vào MH chính**, mở AutoFilm từ biểu tượng đó rồi vào **Phim trên máy → Thêm phim**.
Phim được lưu ngay trên điện thoại, không cần đưa lên Neon. Nhập thêm gói khác của cùng film sẽ gộp các tập lại.

## Kiểm thử

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
```
