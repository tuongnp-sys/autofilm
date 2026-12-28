# AutoFilm

Xưởng làm video tự động chạy trên máy local, dùng tài nguyên miễn phí. Xem lộ trình trong `PLAN.md`.

## Cài đặt

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-factory.txt
Copy-Item .env.example .env
```

Cần có FFmpeg. Nên điền `GEMINI_API_KEY` hoặc `GROQ_API_KEY` trong `.env` để AI chọn đoạn và dịch tốt hơn.

## Video luyện nghe–nói tiếng Anh

```powershell
.\.venv\Scripts\python.exe -m autofilm doctor
.\.venv\Scripts\python.exe -m autofilm search "english conversation"
.\.venv\Scripts\python.exe -m autofilm english "https://www.youtube.com/watch?v=..." --require-cc --pause-for-review
```

Sau khi sửa `workspace/<job_id>/03_plan.json`, chạy tiếp:

```powershell
.\.venv\Scripts\python.exe -m autofilm english --job-id <job_id>
```

Tùy chọn hay dùng: `--aspect horizontal`, `--clips 2`, `--scale 0.5` (xem thử nhanh), `--from-step plan`.
Nguồn cũng có thể là file video trên máy. Kết quả nằm trong `workspace/<job_id>/05_output/`.

## Kiểm thử

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
```
