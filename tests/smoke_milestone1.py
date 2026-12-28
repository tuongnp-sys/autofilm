from __future__ import annotations

from autofilm.core.config import get_settings
from autofilm.media.ffmpeg_ops import change_speed, duration_seconds, make_test_video, reframe
from autofilm.pipelines.demo import run_demo
from autofilm.providers.tts import TTSClient


def main() -> None:
    settings = get_settings()
    smoke_dir = settings.workspace_dir / "_smoke"
    smoke_dir.mkdir(parents=True, exist_ok=True)

    source = make_test_video(smoke_dir / "source.mp4", seconds=2.5)
    slow = change_speed(source, smoke_dir / "slow.mp4", 0.8)
    vertical = reframe(slow, smoke_dir / "vertical.mp4", 1080, 1920)
    assert duration_seconds(vertical) > 2.5

    tts_path = smoke_dir / "hello.mp3"
    words = TTSClient(settings).synthesize("AutoFilm core is ready.", tts_path, language="en")
    assert tts_path.exists() and tts_path.stat().st_size > 0
    assert words, "edge-tts did not return word timings"

    state = run_demo()
    assert state.status.value == "done"
    print(f"SMOKE_OK job={state.job_id} words={len(words)}")


if __name__ == "__main__":
    main()
