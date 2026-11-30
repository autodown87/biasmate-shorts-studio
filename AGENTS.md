# BIASMATE Shorts Pipeline (`AGENTS.md`)

K-POP 팬덤 플랫폼 **BIASMATE (`biasmate.com`)** 의 SNS 홍보용 세로형 숏폼(**1080x1920**, **30fps**, **약 30초**) 자동 제작 파이프라인 프로젝트 규칙 문서입니다.

## 1. 실행 환경
- **OS**: Windows
- **GPU**: NVIDIA GeForce RTX 3090 (VRAM 24GB)
- **Python**: 3.11+ (`requirements.txt` 참고)
- **FFmpeg**: 시스템 PATH의 `ffmpeg` 또는 `imageio-ffmpeg` 내장 바이너리 자동 사용
- **자막 폰트**: `C:\Windows\Fonts\malgunbd.ttf` (Pillow 기반 고해상도 한글 PNG 오버레이 렌더링)

## 2. 폴더 구조 및 역할
- `characters/` : Gemini Image API(Nano Banana 2.1)로 생성된 캐릭터 시트(`#00FF00` 크로마키 배경), `characters/_cutouts/` 누끼 캐시, `characters/motions/` Gemini Omni 1.2 Flash 루프 모션 클립
- `fancams/` : 상단(65%) 영역에 들어갈 K-POP 직캠 원본 영상(`.mp4`, `.mov`, `.mkv`)
- `audio/` : `edge-tts`로 생성된 대사별 MP3/WAV 및 병합 오디오(`full_dialogue.wav`) (Git 제외)
- `scripts/` : 파이프라인 스크립트 및 JSON 대본 파일
- `studio/` : **BIASMATE Shorts Studio** 웹 플랫폼 (FastAPI 백엔드 + 한국어 대시보드 UI, `studio/data/` Git 제외)
- `tools/` / `.venv-lipsync/` : 로컬 RTX 3090 SadTalker 립싱크 도구 및 CUDA PyTorch 격리 환경 (Git 제외)
- `output/` : 최종 렌더링된 1080x1920 MP4 출력 폴더 (Git 제외)

## 3. 보안 및 API 키 규칙
- `.env` 파일의 `GEMINI_API_KEY` 및 `MAKE_WEBHOOK_URL`은 절대 Git에 커밋하거나 로그/출력/채팅에 노출하지 않습니다.
- 선택적 로컬 립싱크/SNS 자동 발행을 위해 `.env`에 아래 환경변수를 추가할 수 있습니다:
  - `MAKE_WEBHOOK_URL` : Make.com(`eu1.make.com`) Custom Webhook URL (YouTube · Instagram · Facebook 동시 업로드용)
  - `LIVEPORTRAIT_DIR` : 로컬 LivePortrait 저장소 경로
  - `ECHOMIMIC_DIR` : 로컬 EchoMimicV2 저장소 경로

## 4. 캐릭터 이미지 파일명 규칙 (`characters/`)
모두 통일된 고퀄리티 세미 3D 애니메이션 화풍 + 단색 크로마키 초록색(`#00FF00`) 배경으로 생성합니다:
- `fan_male_smile.png` / `fan_male_surprised.png` (20대 초반 K-POP 팬 남자: 스트릿 캐주얼 + 응원봉)
- `fan_female_smile.png` / `fan_female_surprised.png` (20대 초반 K-POP 팬 여자: 귀여운 스타일 + 헤드폰 + 응원봉)
- `idol_male_smile.png` / `idol_male_greet.png` (남자 K-POP 아이돌: 무대 의상 + 화려한 헤어 + 인이어)
- `idol_female_smile.png` / `idol_female_greet.png` (여자 K-POP 아이돌: 화려한 무대 의상 + 반짝이는 메이크업 + 인이어)

## 5. 대본 JSON 스키마 (`scripts/*.json`)
```json
{
  "title": "BIASMATE 홍보 숏폼",
  "fancam": "",
  "fancam_fit": "contain",
  "brand_text": "BIASMATE.COM",
  "left_character": "fan_male",
  "right_character": "fan_female",
  "lines": [
    {
      "speaker": "fan_male",
      "expression": "surprised",
      "voice": "ko-KR-InJoonNeural",
      "text": "대사 내용",
      "pause_after": 0.25
    }
  ]
}
```
- `fancam`: 비워두면 `fancams/` 폴더의 첫 번째 영상을 자동 선택하며, 영상이 없으면 안내 플레이스홀더를 생성합니다.
- `fancam_fit`: `"contain"`(기본값, 코너 워터마크 보존) 또는 `"cover"`.
- `speaker`: `"fan_male"`, `"fan_female"`, `"idol_male"`, `"idol_female"` 중 선택.
- `expression`: `"smile"`, `"surprised"`, `"greet"` 중 해당 캐릭터에 존재하는 표정 키 사용.

## 6. 레이아웃 및 렌더링 규칙 (`1080x1920`, 30fps)
- **상단 65% (`1080x1248`)**: `fancams/` 직캠 영상 — 원본 워터마크 유지(`contain` 기본), 무음(`-an`), 전체 대사 길이에 맞춰 루프/트림.
- **하단 35% (`1080x672`)**: 브랜드 그라데이션 스테이지 배경 + `BIASMATE.COM` 배지 + 좌/우 캐릭터(크로마키 제거 RGBA, 화자 강조/바운스 모션 또는 RTX 3090 립싱크) + 굵고 큰 한글 자막.

## 7. 실행 명령어
1. 캐릭터 시트 생성 (Nano Banana 2.1):
   ```powershell
   python scripts/generate_characters.py
   ```
   *(기존 파일 재생성 시 `--force` 옵션 사용)*
2. 캐릭터 모션 루프 생성 (Gemini Omni 1.2 Flash, 하이브리드 `motion` 모드용):
   ```powershell
   python scripts/generate_character_motions.py
   ```
3. 숏폼 영상 렌더링 (상단 65% 직캠 + 하단 35% 캐릭터/자막):
   ```powershell
   # 방식 1: 로컬 RTX 3090 무료 AI 립싱크 (SadTalker)
   python scripts/render_short.py --script scripts/kpop_news_script.json --lipsync sadtalker --output output/test_1_local_lipsync_short.mp4

   # 방식 2: Gemini Omni 1.2 Flash 크로마키 모션 루프 합성
   python scripts/render_short.py --script scripts/kpop_news_script.json --lipsync motion --output output/test_2_omni_hybrid_short.mp4
   ```
   *(옵션: `--fancam fancams/my_clip.mp4`, `--fancam-fit contain|cover`, `--lipsync animate|motion|sadtalker|liveportrait|echomimic`)*
4. 단독 AI 홍보 영상 생성 (Gemini Omni 1.2 Flash 올인원 9:16 1080p 광고):
   ```powershell
   python scripts/generate_omni_ad.py --output output/test_3_omni_full_ad.mp4
   ```
5. Make.com 3채널(YouTube · Instagram · Facebook) 자동 업로드 트리거:
   ```powershell
   python scripts/publish_to_make.py --meta output/sns_01_biasmate_first.meta.json
   ```
6. BIASMATE Shorts Studio 웹 대시보드 실행 (`http://127.0.0.1:8000`):
   ```powershell
   python -m uvicorn studio.app:app --host 127.0.0.1 --port 8000
   ```
   *(또는 프로젝트 루트의 `start_studio.bat` 더블클릭)*
