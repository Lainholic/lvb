# AGENT_SETUP.md — AI 에이전트용 설치 및 커스터마이징 명세서

이 문서는 사용자의 AI 에이전트가 본 저장소(`lvb` — Local Video Blueprint)를 **사용자의 PC 환경과 보유 모델에 맞춰 자동으로 설치·설정·연동**하기 위한 작업 명세서입니다.

---

## 0. 최우선 원칙: 사양 스캔 → 성향 파악 → 맞춤형 모델 추천

1. **먼저 사용자 PC의 사양과 기존 환경을 스캔하세요.**
   - **하드웨어 사양:** GPU 모델명과 VRAM 용량(예: 8GB / 12~16GB / 24GB+), 시스템 RAM, 디스크 여유 공간을 확인합니다.
   - **기존 설치 환경:** 이미 설치된 ComfyUI 경로, Python 가상환경, `models/checkpoints`, `models/loras`, `models/unet`(또는 `diffusion_models`), `models/text_encoders`, `models/vae` 폴더와 로컬 LLM 도구(PromptMill, Ollama, LM Studio 등)를 확인합니다.
2. **사용자의 성향을 묻고, 사양과 취향에 맞는 모델 조합을 추천하세요.**
   - 아래에 적힌 모델 목록은 제작자가 검증한 **참고용 예시(Reference Stack)**일 뿐, 강제 사항이 아닙니다.
   - 사용자에게 원하는 방향(예: **2D 애니 / 실사 / 일러스트 / 3D**, **속도 우선 vs 화질 우선**)을 짧게 물어본 뒤, 확인된 **VRAM·RAM 사양과 취향에 맞는 2~3가지 조합**을 추천하세요.
     - **8GB VRAM 기준:** GGUF Q4 계열 양자화 모델 + 단계별 VRAM 언로드(예: PromptMill 종료 + `comfy.free()`), 가속 병합 모델(예: Wan 2.2 Remix 6스텝) 권장
     - **12~16GB VRAM 기준:** Q5~Q8 GGUF 또는 FP8 모델, 더 높은 해상도·프레임 수 선택 가능
     - **24GB+ VRAM 기준:** FP8/BF16 고정밀 모델, 대형 LLM 또는 고해상도 I2V 모델 추천
     - 이미 PC에 적합한 이미지·영상 모델이 있다면 **추가 다운로드 없이 기존 모델을 활용하는 안**을 최우선 선택지로 함께 제시하세요.
3. **사용자가 조합을 선택한 뒤, 그 모델에 맞게 설정을 조정하세요.**
   - 선택한 모델에 맞춰 아래 3가지를 자동으로 수정합니다.
     1. `config.json` (모델 파일명, 해상도, steps, cfg, sampler, scheduler, style_suffix, negative)
     2. `workflows/image_workflow_api.json` (체크포인트·LoRA 노드 및 강도)
     3. `prompts/image_instruction.txt`, `prompts/video_instruction.txt` (태그 형식 vs 자연어, 2D 애니 vs 실사 등 그림체 지시)
4. **수십 GB 모델 다운로드는 반드시 추천안과 용량을 안내하고 사용자 승인 후 진행하세요.**

---

## 1. 파이프라인 아키텍처 (4단계)

1. **한글 요청 → 그림 프롬프트:**
   - `make_video.py`가 `prompts/image_instruction.txt`의 `{request}`를 채워 PromptMill(`/api/generate`)로 전달합니다.
   - 사용자가 PromptMill 대신 Ollama / OpenAI 호환 로컬 API를 원할 경우, `make_video.py`의 `Dolphin` 클래스를 해당 API로 교체할 수 있습니다. (단, PromptMill은 `[Image] SDXL`, `[Video] Wan2.2` 같은 타깃별 내부 규칙이 함께 적용됩니다.)
2. **그림 생성 (시작 프레임):**
   - ComfyUI `/prompt` API에 `workflows/image_workflow_api.json`을 주입해 `image.png`를 생성합니다.
   - `make_video.py`는 워크플로의 노드 ID `"4"`(positive), `"5"`(negative), `"6"`(EmptyLatentImage), `"7"`(KSampler), `"9"`(SaveImage)를 덮어씁니다. 워크플로를 바꿀 경우 노드 ID 매핑을 함께 맞추세요.
3. **그림 태깅 → 영상 움직임 프롬프트:**
   - `tagger/tag.py <image.png> --sd`를 CPU로 실행해 생성된 그림의 태그를 추출합니다.
   - `prompts/video_instruction.txt`의 `{request}`, `{image_tags}`, `{image_prompt}`를 채워 LLM으로 2~4문장짜리 움직임 프롬프트를 생성합니다.
4. **영상 생성 (I2V):**
   - `make_video.py`가 ComfyUI에 `image.png`를 업로드한 뒤, I2V 워크플로(`workflows/video_workflow_api.json`과 동일 구조)를 실행해 `video.mp4`를 저장합니다.
   - 8GB VRAM 같은 저용량 GPU 환경을 위해 단계마다 `comfy.free()`로 VRAM을 비우고, 영상 단계 직전에 자체 실행한 PromptMill을 종료(`stop_before_video_if_started: true`)합니다.

---

## 2. 참고용 기본 스택 (사용자가 처음부터 설치하길 원할 때)

사용자가 보유한 모델이 없고 예시와 같은 구성을 원할 때만 아래 구성을 안내·설치하세요.

### 필수 도구
1. **ComfyUI** + **[ComfyUI-GGUF](https://github.com/city96/ComfyUI-GGUF)** (GGUF 영상 모델 사용 시)
2. **PromptMill** ([github.com/kekzl/PromptMill](https://github.com/kekzl/PromptMill)) + **Dolphin 3.0 Llama 3.1 8B GGUF** ([Hugging Face](https://huggingface.co/bartowski/Dolphin3.0-Llama3.1-8B-GGUF))
3. **WD ViT Tagger v3** (`tagger/tag.py` 실행용 Python venv: `onnxruntime`, `numpy`, `pandas`, `pillow`)
   - 모델 파일(`model.onnx`, `selected_tags.csv`): [SmilingWolf/wd-vit-tagger-v3](https://huggingface.co/SmilingWolf/wd-vit-tagger-v3)
   - 배치 위치: `tagger/models/wd-vit-tagger-v3/`

### 참고용 모델 배치 (ComfyUI `models/` 기준)
- `checkpoints/`: WAI-illustrious-SDXL (또는 사용자가 원하는 SDXL/Illustrious/Flux 체크포인트)
- `loras/`: 원하는 스타일/디테일 LoRA (없으면 `workflows/image_workflow_api.json`에서 LoRA 노드 제거)
- `unet/` (또는 `diffusion_models/`): Wan 2.2 Remix I2V GGUF high / low ([Hugging Face](https://huggingface.co/BigDannyPt/Wan-2.2-Remix-GGUF)) 또는 사용자가 선택한 I2V 모델
- `text_encoders/`: umT5-XXL fp8 (공식 라이선스가 명시된 배포본 사용 권장)
- `vae/`: Wan 2.1 VAE ([Comfy-Org/Wan_2.1_ComfyUI_repackaged](https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged))

> **Wan 2.2 Remix 사용 시 주의:** lightx2v 가속 LoRA가 이미 병합되어 있으므로 별도 lightx2v LoRA를 추가하지 마세요. 기본 권장값은 `steps: 6` (high `0~3`, low `3~끝`), `cfg: 1.0`, `shift: 5.0`, `euler / simple`, `480x848`, `16fps`입니다. 다른 Wan 2.2 모델을 쓸 때는 해당 모델 제작자의 권장 steps/cfg/LoRA 설정으로 변경하세요.

---

## 3. 에이전트 세팅 절차

1. `config.example.json`을 `config.json`으로 복사합니다.
2. 사용자 PC의 실제 경로를 `config.json`에 반영합니다.
   - `comfy.dir`, `comfy.python`
   - `promptmill.launcher` (또는 다른 LLM 연동 시 `make_video.py` 수정)
   - `tagger.python`, `tagger.script`
3. 사용자가 선택한 모델에 맞게 `config.json`과 `workflows/image_workflow_api.json`을 업데이트합니다.
   - 실사 등 2D 애니가 아닌 그림체를 원할 경우:
     - `prompts/image_instruction.txt`의 `Art style` 및 `Never use ...` 규칙 수정
     - `prompts/video_instruction.txt`의 `style-lock line` 수정
     - `config.json`의 `video.style_suffix` 및 `video.negative`에서 `photorealistic, realistic, photo` 제거
     - `make_video.py`의 `BAD_STYLE` 필터 조정
4. **동작 검증:**
   - `python tagger/tag.py --help` 실행 확인
   - ComfyUI `/system_stats` 및 PromptMill `/health` 응답 확인
   - 짧은 시험 생성 실행: `python make_video.py "고양이가 구르면서 장난치는 영상을 만들어줘" --frames 49`
   - `output/<timestamp>/`에 `image.png`, `image_prompt.txt`, `video_prompt.txt`, `video.mp4`가 정상 생성되었는지 확인 후 사용자에게 보고합니다.
