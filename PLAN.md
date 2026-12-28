# AutoFilm — Khung Kế Hoạch Xây Dựng Xưởng Làm Phim Tự Động (0đ / Free-Tier First)

> **Mục tiêu:** Xây dựng xưởng sản xuất video tự động **đa thể loại** trên nền kiến trúc mô-đun (`Core Engine + Provider Plugin + Pipelines`), vận hành được hoàn toàn bằng **tài nguyên miễn phí / Free-tier** ở giai đoạn đầu, đồng thời dễ dàng nâng cấp lên API trả phí hoặc model mạnh hơn sau này chỉ bằng cách đổi cấu hình.

---

## 1. Môi trường máy đã kiểm tra & cài đặt (Baseline)

| Thành phần | Trạng thái | Chi tiết thực tế trên máy |
|---|---|---|
| Hệ điều hành | Sẵn sàng | Windows (`win32`), PowerShell |
| CPU / RAM | Sẵn sàng | AMD Ryzen 5 PRO 4650U (6 nhân / 12 luồng), 16 GB RAM |
| GPU | Lưu ý | AMD Radeon Graphics tích hợp (512 MB, **không có NVIDIA CUDA**) |
| Ổ đĩa `D:` | Sẵn sàng | Còn trống ~552 GB |
| Python + venv | Đã thiết lập | Python `3.12.10` + `.venv` trong thư mục dự án |
| FFmpeg / FFprobe | Đã cài đặt | `9.1-full_build` (qua `winget Gyan.FFmpeg`) |
| Git / Node.js | Có sẵn | Git `2.55.0`, Node.js `v24.19.0` |
| Gói Python nền tảng | Đã cài trong `.venv` | `yt-dlp`, `edge-tts`, `faster-whisper`, `Pillow`, `httpx`, `pydantic`, `PyYAML`, `python-dotenv`, `rich`, `typer` |
| Font hỗ trợ Tiếng Việt + IPA | Có sẵn | `Segoe UI` (`segoeui.ttf`, `segoeuib.ttf`), `Arial` (`arial.ttf`, `arialbd.ttf`) |

### Quy tắc vận hành quan trọng trên máy này
1. **Windows Application Control:** Một số file `.exe` shim không ký số (như `pip.exe`) bị hệ thống chặn. **Luôn chạy các lệnh Python qua module:**
   ```powershell
   .\.venv\Scripts\python.exe -m pip ...
   .\.venv\Scripts\python.exe -m yt_dlp ...
   .\.venv\Scripts\python.exe -m autofilm ...
   ```
2. **Tối ưu phần cứng (không có GPU NVIDIA):**
   - Không chạy model tạo ảnh/video AI local nặng (ComfyUI Flux/Wan).
   - Ưu tiên **Cloud Free-tier API** cho LLM, Whisper ASR tốc độ cao, tạo ảnh AI; kết hợp **CPU local nhẹ** cho `FFmpeg` (`libx264 -preset veryfast`), `Pillow`, `edge-tts`, và `faster-whisper` (`base`/`small`, `compute_type="int8"`).

---

## 2. Bộ tài nguyên 0đ & Chiến lược Fallback

Mọi dịch vụ ngoài đều đi qua lớp `Provider` để tự động chuyển dự phòng khi chạm rate-limit (`429`) hoặc mất kết nối:

| Năng lực | Primary (Miễn phí) | Fallback 1 (Miễn phí) | Fallback 2 (Offline / Local) |
|---|---|---|---|
| **LLM (kịch bản, tuyển đoạn, dịch, từ vựng)** | Google Gemini API (Free Tier) | Groq API (Llama/Qwen Free) | OpenRouter (`:free`) / Chế độ sửa JSON thủ công |
| **ASR (bóc băng + word timestamps)** | Groq Whisper API (Free, rất nhanh) | `faster-whisper` local (`int8` trên CPU) | Phụ đề gốc tải kèm từ `yt-dlp` |
| **TTS (giọng đọc Anh / Việt)** | `edge-tts` (Neural Voices + word timings) | — | Mở rộng sau: Piper / Kokoro CPU |
| **Video nguồn học tiếng Anh** | `yt-dlp` (ưu tiên nguồn Creative Commons / giáo dục mở / file local) | — | File MP4/MKV có sẵn trên đĩa |
| **Stock Footage & Ảnh** | Pexels API (Free) | Pixabay API (Free) | Kho asset local trong `assets/` |
| **Ảnh AI (thể loại kể chuyện)** | Pollinations / Hugging Face Inference Free | Cloudflare Workers AI (Free) | Stock ảnh/video + Ken Burns |
| **Dựng phim, Phụ đề, Đồ họa** | `FFmpeg` + phụ đề `.ASS` + `Pillow` (100% local) | — | — |

---

## 3. Kiến trúc thư mục mục tiêu

```text
autofilm/
├── PLAN.md                         # Bản kế hoạch & kiến trúc dự án
├── requirements.txt                # Thư viện web cho Vercel
├── requirements-factory.txt        # Thư viện xưởng dựng phim local
├── .env.example                    # Mẫu khóa API miễn phí
├── .gitignore
├── config/
│   ├── providers.yaml              # Thứ tự ưu tiên provider & model miễn phí
│   └── presets/
│       ├── english_shadowing.yaml  # Preset 9:16 & 16:9 cho luyện nghe nói
│       └── story_shorts.yaml       # Preset cho video kể chuyện / kiến thức
├── autofilm/
│   ├── __init__.py
│   ├── __main__.py                 # Entry point: python -m autofilm
│   ├── cli.py                      # Giao diện dòng lệnh (Typer + Rich)
│   ├── core/
│   │   ├── config.py               # Đọc .env + providers.yaml (Pydantic)
│   │   ├── models.py               # Schema dữ liệu chuẩn (Transcript, Clip, Scene, Job)
│   │   ├── project.py              # Quản lý thư mục job & lưu/đọc checkpoint JSON
│   │   └── orchestrator.py         # Chạy pipeline theo từng step, hỗ trợ --resume / --from-step
│   ├── providers/
│   │   ├── base.py                 # Giao diện trừu tượng (LLM, ASR, TTS, Media)
│   │   ├── llm.py                  # Gemini + Groq + OpenRouter với retry & fallback
│   │   ├── asr.py                  # Groq Whisper + faster-whisper local
│   │   ├── tts.py                  # edge-tts kèm xuất word timestamps
│   │   ├── language.py             # Dịch & IPA dự phòng không cần key
│   │   ├── downloader.py           # Wrapper yt-dlp (tải video, metadata, phụ đề, lọc giấy phép)
│   │   ├── stock.py                # Pexels + Pixabay API client
│   │   └── image_ai.py             # Free AI Image provider (Pollinations / HF / Cloudflare)
│   ├── media/
│   │   ├── ffmpeg_ops.py           # Cắt, làm chậm 0.8x giữ pitch, crop 9:16/16:9, Ken Burns, trộn BGM
│   │   ├── subtitles.py            # Sinh file .ASS (song ngữ EN-VI, highlight từ khóa, karaoke)
│   │   └── cards.py                # Sinh thẻ tiêu đề, thẻ từ vựng IPA, thanh đếm ngược (Pillow)
│   └── pipelines/
│       ├── base.py                 # BasePipeline interface
│       ├── english_shadowing/      # [Pipeline 1] Tuyển chọn & dựng video luyện nghe-nói tiếng Anh
│       │   ├── pipeline.py
│       │   ├── curation.py
│       │   ├── prompts.py
│       │   └── composer.py
│       └── story_shorts/           # [Pipeline 2] Kể chuyện / Kiến thức (Stock + Ảnh AI + TTS)
│           ├── pipeline.py
│           ├── prompts.py
│           └── composer.py
├── assets/
│   ├── bgm/                        # Nhạc nền miễn phí bản quyền (CC0 / Pixabay)
│   └── fonts/                      # Font tùy chỉnh bổ sung (nếu muốn ngoài Segoe UI / Arial)
├── workspace/                      # Dữ liệu làm việc & output từng job (không commit git)
│   └── <job_id>/
│       ├── project.json            # Trạng thái job & danh sách step đã hoàn thành
│       ├── 01_source/              # Video gốc & audio trích xuất
│       ├── 02_transcript.json      # Transcript kèm word-level timestamps
│       ├── 03_plan.json            # Kết quả tuyển chọn / kịch bản (có thể sửa tay trước khi render)
│       ├── 04_assets/              # Subtitles .ass, thẻ từ vựng, giọng đọc, clip trung gian
│       └── 05_output/              # Video thành phẩm (.mp4) + metadata.txt
└── tests/                          # Unit & smoke tests
```

---

## 4. Lộ trình triển khai chi tiết (4 Milestones)

### Milestone 1 — Core Engine & Khung Xương (Nền tảng dùng chung)
**Mục tiêu:** Chạy được bộ máy lõi độc lập, có kiểm thử cơ bản, sẵn sàng cắm mọi thể loại video.
- [x] `autofilm/core/config.py` + `config/providers.yaml`: nạp cấu hình `.env` & danh sách fallback.
- [x] `autofilm/core/models.py`: định nghĩa Pydantic schemas cho `JobState`, `WordTiming`, `TranscriptSegment`, `VocabItem`, `EnglishClipPlan`, `StoryScene`.
- [x] `autofilm/core/project.py` & `orchestrator.py`: lưu checkpoint sau mỗi bước, hỗ trợ chạy tiếp (`--resume`) hoặc chạy lại từ 1 bước (`--from-step`).
- [x] `autofilm/providers/llm.py`: hỗ trợ Gemini Free → Groq Free → OpenRouter Free, ép trả về JSON hợp lệ + tự retry khi lỗi `429`.
- [x] `autofilm/providers/asr.py`: tích hợp `Groq Whisper` + `faster-whisper` local (`int8`, word timestamps).
- [x] `autofilm/providers/tts.py`: tích hợp `edge-tts` tạo MP3 + danh sách word timings (Anh/Việt).
- [x] `autofilm/media/ffmpeg_ops.py`: cắt đoạn chính xác, đổi tốc độ giữ nguyên cao độ giọng (`atempo`), chuyển khung hình `9:16` (blur background hoặc smart crop) và `16:9`, đốt phụ đề `.ASS`, ghép nối nhiều phân đoạn mượt mà, auto-ducking nhạc nền.
- [x] `autofilm/cli.py`: lệnh `doctor` (kiểm tra nhanh FFmpeg, API keys, fonts, `.venv`).

### Milestone 2 — Pipeline 1 (MVP): Video Luyện Nghe–Nói Tiếng Anh (`english_shadowing`)
**Mục tiêu:** Đưa vào 1 URL video tiếng Anh (hoặc file MP4 local) → tự động tuyển chọn đoạn hay và xuất ra video luyện nghe–nói hoàn chỉnh (9:16 hoặc 16:9).
- [x] **Step 1 — Ingest (`downloader.py`):** Tải video nguồn qua `python -m yt_dlp` (có tùy chọn tìm kiếm/ưu tiên Creative Commons hoặc nhận file local), tách audio chuẩn 16kHz WAV cho ASR.
- [x] **Step 2 — Transcribe & Align:** Bóc băng có timestamp chính xác từng từ (`02_transcript.json`).
- [x] **Step 3 — AI Curation & Lesson Design:**
  - Quét transcript, tuyển chọn **1–3 đoạn hội thoại đắt giá nhất** (15–45 giây, trọn vẹn ngữ cảnh, phát âm rõ, giàu cụm từ thực tế).
  - Gắn nhãn trình độ (`A2` / `B1` / `B2`), dịch tiếng Việt tự nhiên theo ngữ cảnh giao tiếp.
  - Trích xuất **3–5 từ vựng / phrasal verbs / idioms** kèm phiên âm **IPA**, nghĩa tiếng Việt và câu ví dụ.
  - Lưu ra `03_plan.json` (hỗ trợ chế độ `--pause-for-review` để người dùng chỉnh tay câu chữ trước khi render).
- [x] **Step 4 — Assets & Subtitles (`subtitles.py`, `cards.py`):**
  - Sinh phụ đề `.ASS`: chế độ chỉ tiếng Anh (Vòng 1), song ngữ Anh–Việt kèm tô màu nổi từ vựng mục tiêu (Vòng 2).
  - Sinh thẻ tiêu đề (Intro), thẻ phân vòng (`Lần 1: Nghe tự nhiên` → `Lần 2: Nghe chậm 0.8x + Song ngữ` → `Lần 3: Nhại theo / Shadowing`), và thẻ tổng hợp từ vựng (Outro) bằng `Pillow`.
  - Tạo giọng đọc nhắc từ vựng cuối bài bằng `edge-tts`.
- [x] **Step 5 — Compose & Export:**
  - Ghép 3 vòng học tập + khoảng dừng Shadowing (tự tính thời lượng dừng = `1.2x` độ dài từng câu + thanh đếm ngược trực quan).
  - Xuất `.mp4` chuẩn `1080x1920` (TikTok/Shorts/Reels) hoặc `1920x1080` (YouTube) + sinh `metadata.txt` (tiêu đề, mô tả, hashtag).
- [x] **Nghiệm thu Milestone 2:** Chạy thử end-to-end trên 1 video tiếng Anh công khai / mẫu local, kiểm tra đồng bộ âm–hình–phụ đề và hiển thị tiếng Việt + IPA không lỗi font.

**Cập nhật hướng học tiếng Anh:** Trên máy, mỗi bài luôn lưu video sạch giữ nguyên hình và giọng người thật để học offline. Trên web, bài từ YouTube nhúng video gốc và chỉ lưu audio. Mỗi bài kèm audio chỉ nghe, phụ đề rời và lời thoại toàn bài. Người học dùng trình phát web trong `studio/` để bật chữ khi cần, lặp câu, nói theo hoặc chỉ nghe. Nội dung được gom theo Film → Tập → Phần, hỗ trợ cả file .mp3 và lọc theo level.

### Milestone 3 — Pipeline 2 (Đa thể loại): Video Kể Chuyện / Kiến Thức (`story_shorts`)
**Mục tiêu:** Chứng minh tính đa thể loại của lõi xưởng — chỉ cần nhập 1 chủ đề hoặc ý tưởng → xuất video hoàn chỉnh 0đ.
- [ ] `providers/stock.py`: kết nối Pexels API & Pixabay API (tải video/ảnh HD miễn phí theo từ khóa tiếng Anh của từng cảnh).
- [ ] `providers/image_ai.py`: kết nối API tạo ảnh AI miễn phí (Pollinations / HF / Cloudflare) cho thể loại truyện ngắn/hoạt hình tĩnh.
- [ ] `pipelines/story_shorts/`:
  - LLM tạo kịch bản & `storyboard.json` (chia từng cảnh + từ khóa stock / prompt ảnh).
  - `edge-tts` tạo giọng đọc toàn bài + căn thời lượng chính xác cho từng cảnh.
  - Tự áp hiệu ứng **Ken Burns (zoom/pan)** cho ảnh tĩnh hoặc cắt ghép stock footage khớp nhịp.
  - Đốt phụ đề karaoke highlight từng từ (`.ASS`) + trộn nhạc nền auto-ducking.

### Milestone 4 — Giao Diện Studio & Sản Xuất Hàng Loạt (Batch)
**Mục tiêu:** Vận hành xưởng dễ dàng hằng ngày mà không cần gõ nhiều lệnh.
- [ ] Batch runner: nạp danh sách nhiều URL hoặc nhiều chủ đề từ file CSV/YAML để chạy nối tiếp qua đêm.
- [ ] Web Studio nhẹ (FastAPI + giao diện duyệt trực quan): dán link/chủ đề, xem trước các đoạn LLM chọn, sửa bản dịch/từ vựng trực tiếp trên trình duyệt, bấm **Render**.
- [ ] Theo dõi quota miễn phí theo ngày & quản lý thư viện video đã xuất.

---

## 5. Tài khoản Free-Tier nên tạo trước khi chạy (Miễn phí 100%)

1. **Google AI Studio (Gemini API Free Tier)** — dùng cho LLM chính (rất mạnh với cả tiếng Anh & tiếng Việt).
2. **Groq Console (Free Tier)** — dùng cho Whisper ASR siêu tốc (bóc băng 10 phút video chỉ mất vài giây) và LLM dự phòng.
3. **Pexels API** & **Pixabay API** *(cần cho Milestone 3 — video kiến thức/kể chuyện)* — miễn phí, lấy key trong vài phút.
4. *(Tùy chọn)* **OpenRouter** (các model `:free`) làm dự phòng thêm cho LLM.

> **Lưu ý bản quyền cho Pipeline Tiếng Anh:** Hệ thống sẽ hỗ trợ cờ lọc giấy phép Creative Commons và khuyến khích cắt đoạn ngắn tập trung vào giá trị giáo dục biến đổi (giải thích cụm từ, phát âm, dịch ngữ cảnh, bài tập shadowing) thay vì re-up nguyên gốc.
