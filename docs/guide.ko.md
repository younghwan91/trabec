# trabec 사용 안내

처음이라면 [README](../README.ko.md) 부터.

<!-- toc -->
- [설치와 테스트](#설치와-테스트)
- [스튜디오에서 돌리기](#스튜디오에서-돌리기)
- [연구용 대시보드](#연구용-대시보드)
- [GPU 쓰기](#gpu-쓰기)
- [Google Colab 에서 돌리기](#google-colab-에서-돌리기)
- [명령줄](#명령줄)
- [내 문제 넣기](#내-문제-넣기)
- [Modal 에서 돌리기](#modal-에서-돌리기)
- [영상 만들기](#영상-만들기)
- [에이전트 쓰기](#에이전트-쓰기)
<!-- /toc -->

## 설치와 테스트

trabec 은 저장소를 내려받아 씁니다. 예제와 장면 파일은 파이썬 패키지에 들어 있지 않고, PyPI 에도 없습니다.
전체 테스트는 Linux 에서 돌립니다. 스튜디오는 Apple 실리콘 Mac 의 macOS 15 에서도 시험했고 macOS 14 이상이 필요합니다. Intel Mac 은 맞는 PyTorch 빌드가 없어 쓸 수 없습니다. Windows 에서는 WSL 을 써 볼 수 있지만 시험하지 않았습니다.
[uv](https://docs.astral.sh/uv/) 로 Python 3.12 환경을 만들고 빠른 테스트를 돌립니다. 테스트는
스레드 1개로 고정되며, `TRABEC_THREADS=<n>` 으로 바꿀 수 있습니다.

```bash
uv sync --extra dashboard --extra cloud --extra agent --group viz
uv run --extra dashboard --extra cloud --extra agent --group viz pytest -m "not fem and not gpu and not slow"
```

## 스튜디오에서 돌리기

```bash
uv run --extra studio trabec studio
```

`http://127.0.0.1:8780/` 이 열리고, 포트가 쓰이고 있으면 다음 빈 포트로 넘어갑니다. `--port <n>` 으로 포트를 고르고, `--no-browser` 를 주면 주소만 알려 줍니다. Ctrl+C 를 누르면 스튜디오와 돌고 있던 계산이 함께 끝납니다.

- **상자로 시작하기.** 첫 화면에서 크기를 적습니다. 나중에 바꿀 수도 있습니다.
- **STL 로 시작하기.** 그 모양 안에서 재료를 둘 곳을 찾습니다. 빈틈없이 닫힌 형상이어야 하고 삼각형은 50,000개까지입니다. 단위는 mm 로 읽으며, 인치로 만든 파일은 배율을 25.4 로 두면 됩니다. STEP 파일은 읽지 않으니 CAD 에서 STL 로 내보내 주세요.
- **조건 놓기.** 위쪽 도구(**지지**, **힘**, **열**, **채움**, **비움**)를 고른 뒤 부품을 누르거나 끕니다. **지지**로 상자를 누르면 그 면 전체를 고정합니다. **채움**과 **비움**은 부품을 관통합니다. 왼쪽 목록에는 정한 조건과 빠진 조건이 나옵니다. 목록이나 부품에서 항목을 고르면 값을 바꿀 수 있고, 위치는 숫자로도 적을 수 있습니다.
- **하중 조건과 재료.** 한 조건에 든 하중은 함께 작용하고, 모든 조건을 견디는 모양을 찾습니다. 목록에 있는 재료의 값은 흔히 쓰는 대표값입니다.
- **장면 파일 열기.** 직접 쓴 [장면 파일](../problems/scenes/)도 열 수 있습니다. 이런 부품의 크기는 바꿀 수 없습니다. 메시를 쓰는 장면 파일은 받지 않으니 STL 을 바로 열거나 [명령줄](#명령줄)에서 돌리세요.
- **상한.** 셀은 200,000개까지입니다.
- **확인하기.** 엔진이 요약한 조건을 영어 그대로 보여 줍니다. 확인하면 그 조건을 그대로 담은 사본으로 계산합니다. 나중에 찾기 쉽게 실행 이름을 적을 수 있고, 비워 두면 부품 이름을 씁니다. 같은 컴퓨터의 다른 프로그램도 같은 요청을 보낼 수 있어서, 터미널에서 다이제스트를 입력하는 확인보다는 약합니다.
- **멈추고 이어 하기.** 페이지를 닫아도 계산은 계속됩니다. 계산은 300단계에서 스스로 멈춥니다. 그때까지 수렴하지 않았으면 **이어서 하기**로 단계 상한을 늘려 마지막 저장 단계부터 계속합니다. 그 전에 직접 멈춘 계산은 처음부터 다시 해야 하고, 한 번 이어서 하던 계산은 멈춰도 다시 이어 갈 수 있습니다.
- **3D 프린트.** 스튜디오가 도는 컴퓨터에 Bambu Studio, OrcaSlicer, PrusaSlicer, UltiMaker Cura 가 있으면 결과 화면에서 바로 엽니다. `PATH`, Flatpak, Mac 의 `/Applications` 에서 찾습니다. 없으면 단위가 적힌 3MF 파일을 내려받으세요. 슬라이싱과 출력은 슬라이서에서 합니다.
- **진동.** 힘을 받는 부품은 결과 화면에서 고유 진동수를 계산할 수 있습니다. 재료의 밀도와, 모터처럼 부품에 얹는 물건의 무게를 적습니다. 가능하면 셀을 절반 크기로 나눠 한 번 더 풀며, 두 값이 가까울수록 믿을 만합니다. 명령줄에서는 `trabec modes <실행 폴더>` 를 씁니다. 최적화가 특정 진동수를 목표로 하지는 않습니다.
- **파일 위치.** 모두 `build/studio/` 에 있으며 저절로 지워지지 않습니다. 폴더를 지우려면 스튜디오를 먼저 끄세요. 지난 실행도 함께 사라집니다.
- **업데이트.** 위쪽의 **업데이트**를 누르면 GitHub 에서 최신 릴리스를 확인해 바뀐 점을 보여 주고, 저장소를 그 버전으로 올립니다. 스튜디오는 저절로 다시 켜지고, 만든 부품과 결과는 그대로 남습니다. 버튼을 누를 때만 확인하며, 원하면 화면을 열 때마다 확인하게 할 수 있습니다. 고친 파일이 없는 `main` 브랜치에서만 동작하고, 아니면 입력할 명령을 보여 줍니다. 계산 중에는 업데이트하지 않습니다. 멈춰 둔 실행은 새 버전에서 이어서 계산하지 못할 수 있습니다.
- **말로 조건 채우기.** 이 컴퓨터에 `ANTHROPIC_API_KEY`(`uv sync --extra agent`)나 Claude Code(`PATH` 의 `claude`)가 있으면 조건 화면 아래에 입력 칸이 나타납니다. 처음 보낼 때 적은 말과 현재 조건이 Anthropic 으로 전송됨을 알리고 동의를 받습니다. 바뀐 항목이 강조되고 짐작한 것과 **되돌리기** 버튼이 함께 보입니다. 확인과 실행은 지금처럼 사람이 합니다.
- **여럿이 쓰는 컴퓨터.** 스튜디오는 `127.0.0.1` 에서만 응답하지만 로그인이 없습니다. 같은 컴퓨터의 다른 계정도 열 수 있습니다.

### 스튜디오 화면 예시

<table>
<tr>
<td width="50%" valign="top"><img alt="trabec studio에서 길이 120 mm 상자를 만들고, 힘 도구로 윗면에 하중을 하나 더 놓아 화살표 옆에 250 N을 적고, 비움 도구로 부품에 구멍을 내는 화면" src="media/studio-own.gif" width="100%"><br><sub><b>내 부품 만들기.</b> 상자 크기를 정하거나 STL을 열고 힘·지지·구멍을 직접 배치합니다.</sub></td>
<td width="50%" valign="top"><img alt="trabec studio에서 벽 브래킷을 고르고 하중을 100 N에서 250 N으로, 흔들림을 30도에서 50도로 바꾸자 3D 미리보기가 따라 바뀌고 확인 창이 열리는 화면" src="media/studio-conditions.gif" width="100%"><br><sub><b>조건 정하기.</b> 하중 크기와 방향 흔들림을 바꾸고 확인 창에서 조건을 검토합니다.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="trabec studio의 실행 화면에서 16,384셀 방열판(1.25 mm)이 가열 바닥과 차가운 막대 두 개 사이에 자라는 화면" src="media/studio-heat.gif" width="100%"><br><sub><b>열전도 실행.</b> 16,384셀 방열판(1.25 mm)이 칩과 T = 0 냉각 막대 두 개 사이에서 자랍니다.</sub></td>
<td width="50%" valign="top"><img alt="두 개의 고정 T = 0 냉각 막대로 열을 전도하는 방열판(1.0 mm 셀 32,000개)의 정상상태 온도 히트맵(0.0~5.5 K)" src="media/heat-sink-heatmap.gif" width="100%"><br><sub><b>순수 열전도 히트맵.</b> 32,000셀 방열판(1.0 mm, 191단계)의 10 W 기준 냉각 막대 대비 온도 상승(ΔT).</sub></td>
</tr>
</table>

## 연구용 대시보드

여러 실행을 한꺼번에 살펴보는 별도의 페이지입니다. 실행 목록, 수렴 곡선, 3D 형상, 지출을 보여 줍니다. 이 프로젝트의 연구에 쓰려고 만들었고 화면은 한국어입니다. Linux 에서만 시험했습니다.

<p align="center"><img alt="연구용 대시보드에서 예제 실행 다섯 개의 목록, 다리 상판 실행의 수렴 곡선, 3D 형상이 차례로 나오는 화면" src="media/dashboard.gif" width="520"></p>

```bash
mkdir -p build && cp dashboard/config.example.toml build/dashboard.toml
uv run --extra dashboard python -m dashboard --config build/dashboard.toml
```

두 번째 명령을 실행하기 전에 `build/dashboard.toml` 의 `roots` 를 저장소를 내려받은 폴더로 바꾸세요. 기본값은 `~/git/trabec` 입니다. 그런 다음 `http://127.0.0.1:8770/` 을 엽니다. 스튜디오의 실행을 뺀 `build/` 아래의 실행이 나옵니다.

## GPU 쓰기

`uv sync` 는 CPU용 PyTorch 를 설치합니다. NVIDIA GPU 를 쓰려면 CUDA 빌드로 바꾸고, uv 가 CPU 빌드로 되돌리지 않게 합니다.

```bash
uv pip install --index-url https://download.pytorch.org/whl/cu132 "torch==2.16.0+cu132"
uv run --no-sync trabec p0 run problems/cantilever.yaml --out build/run --device cuda
```

기록된 GPU 계산이 쓴 빌드입니다(Modal, Tesla T4). `trabec devices` 를 실행하면 PyTorch 가 찾은 GPU 가 나옵니다.

**스튜디오에서 쓰기.** uv 가 CUDA 빌드를 그대로 두도록 아래처럼 시작한 뒤, **양과 셀**의 **계산 장치**에서 GPU 를 고릅니다.

```bash
uv run --no-sync trabec studio
```

GPU 가 늘 빠른 것은 아닙니다. 외팔보의 최적화 한 단계에 걸린 시간(초)입니다. 2026-12-30 에 쟀고, 여섯 번째 단계부터의 평균입니다.

| 셀 | 데스크톱 CPU (i5-13400, 스레드 4개) | 클라우드 CPU (4코어) | Tesla T4 (2018년 출시), 클라우드 2코어 |
|---:|---:|---:|---:|
| 1,536 | 0.05 | 0.21 | 0.10 |
| 24,000 | 0.88 | 2.97 | 0.78 |
| 98,304 | 8.2 | 재지 않음 | 8.4 |

더 새로운 GPU 는 재지 않았습니다. AMD 와 Apple 의 GPU 는 지원하지 않아 스튜디오가 CPU 로 계산합니다.

## Google Colab 에서 돌리기

Python, `uv`, CUDA 를 로컬에 설치하지 않고 [notebooks/trabec_quickstart.ipynb](../notebooks/trabec_quickstart.ipynb) ([Open in Colab](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb)) 로 바로 실행합니다.

- **런타임:** `런타임 → 런타임 유형 변경 → T4 GPU` 를 고릅니다(무료 티어·CPU 모두 동작).
- **의존성:** 저장소를 clone 한 뒤 Colab 에 없는 소형 패키지 5개(`trimesh`, `shapely`, `mapbox-earcut`, `rtree`, `threadpoolctl`)만 설치합니다. Colab 기본 CUDA PyTorch(테스트 기준 `2.14.1+cu130`)는 건드리지 않습니다.
- **폼 설정:** 예제(`cantilever`, `wall_bracket`, `fin_sink`, `heat_sink`, `heated_bracket`, `bridge_deck`, `drone_frame`), `h_mm`, `max_iter`, `tol_schedule`, `device`(`auto`/`cuda`/`cpu`), 내보내기 형식(`stl`/`3mf`)을 고릅니다.
- **결과 표시 기준:** `converged` 와 `check_ok` 가 모두 참일 때만 수치, `design.png`, 메시 내보내기를 보여 주며 응력 주의사항을 함께 적습니다.
- **무료 T4 측정값:** `cantilever.yaml` 이 약 51초 만에 수렴(188단계, `J: 2.0388 → 0.2006`)하고 `design_smooth.stl`(472.7 KiB) 을 내보냈습니다.

SSH 서버나 에이전트에서 브라우저 없이 돌리려면 [`google-colab-cli`](https://github.com/googlecolab/google-colab-cli) (`uv tool install google-colab-cli`) 를 설치해 `colab new --gpu T4`, `colab upload`, `colab exec`, `colab download`, `colab stop` 으로 실행합니다. 이때 `uv sync` 대신 Colab 기본 CUDA `torch` 를 그대로 유지해야 합니다.

## 명령줄

문제 파일(`problems/*.yaml`)을 하나 주면 설계 한 번, Q4 판정, 이득의 상한을 계산합니다. 결과는
`--out` 폴더에 JSON 과 그림으로 남습니다.

```bash
uv run trabec p0 run problems/cantilever.yaml --out build/run      # 설계 한 번: design.stl, design.png, check.json, final.json
uv run trabec export build/run                                     # 3D 프린트용 매끄러운 STL(--format 3mf 도 가능): design_smooth.stl, design_smooth.stl.print.json
uv run trabec mesh-error build/run                                 # 선택: 셀 크기가 결과 수치를 얼마나 바꾸는가: mesh_error.json
uv run trabec p0 q4 problems/cantilever.yaml --out build/q4        # 불확실성을 넣은 설계가 다르고 더 나은가: q4.json
uv run trabec p0 profile problems/cantilever.yaml --out build/prof # 단계별 시간과 이득의 상한: profile.json
uv run python -m trabec.examples.cold_plate --nx 96 --ny 96 --steps 110 --out build/coldplate # 2.5D 층류 CHT + 수밀 3D STL
```

`--h`(격자 크기, mm), `--device`, `--precond`, `--threads`, `--max-iter` 로 실행 조건을 바꿉니다.
모든 시간 기록에는 실행 환경(스레드 수, torch 버전, 장치)이 함께 저장됩니다.

`--tol-schedule relaxed` 를 주면 최적화하는 동안 해석을 덜 정밀하게 풉니다. 작은 문제 다섯 개에서 해석 반복 계산이
기본값의 28~44 % 로 줄었고, [측정되는 손해는 없었습니다](results/README.md#can-the-solves-be-looser-while-optimizing).
보고하는 수치는 그대로 1e-8 로 다시 풉니다. `--resume` 으로 이어 갈 때도 같은 옵션을 줘야 합니다.

한 번에 끝나지 않는 긴 `run` 은 `--max-seconds` 로 끊고 `--resume` 으로 이어 갑니다. `session.pt` 에
최적화 상태가 남아 있어, 같은 인자로 다시 부르면 끊긴 반복부터 이어서 돌립니다. 코드나 조건이 다르면
이어 가지 않고 거부합니다. 단 `--max-iter` 는 반복 상한일 뿐이라, 저장된 반복 수 이상으로 바꿔 이어 갈 수
있고 바뀐 기록은 options 의 `max_iter_changes` 에 남습니다. Modal 에서는 앞 호출의 결과 폴더를 `TRABEC_MODAL_UPLOAD` 로 올리고
`--resume <그 폴더>` 로 이어 갑니다.

최적화는 응력이 아니라 컴플라이언스를 줄입니다. 그래서 0/1 설계의 von Mises 응력도 `final.json` 의 `stress` 에
함께 남깁니다. 하중 조건마다 다음 값이 있습니다.

- `peak`, `percentiles`: 불확실한 하중에 대한 제곱평균제곱근 `sqrt(E[vm²])` (MPa). `peak` 에는 위치와, 그 셀이 하중이나 고정부에 닿는지도 적힙니다. `peak_away` 는 그런 셀을 뺀 최댓값입니다.
- `sampled_peak`: 시드를 고정한 하중 1000개에서 최대 응력이 흩어지는 정도. 가장 큰 응력이 걸리는 셀이 하중마다 달라서 보통 `peak` 보다 큽니다.

복셀 표면의 셀 중심 값이라 `h` 를 줄여도 수렴하지 않습니다. 하중, 고정부, 안쪽 모서리에서는 너무 크고, 얇은 부재가
휘는 곳에서는 너무 작게 나옵니다. 강도 판정이 아니며 안전율도 내지 않습니다. 열전도 문제에는 응력이 없고, 파일에 그렇게 적힙니다.

`mesh-error` 는 끝난 실행의 0/1 설계를 셀마다 2×2×2, 4×4×4 로 쪼개 다시 풉니다. 최적화는 다시 하지 않고,
하중과 고정부의 크기(mm)도 그대로입니다. `mesh_error.json` 에 하중 조건별 평균과 표준편차가 격자 세 개에 대해 남습니다.

- 두 번째 변화가 첫 번째의 0.7 배를 넘으면 **격자 수렴 안 됨**(`not mesh-converged`)으로 적고 오차를 내지 않습니다.
- 그렇지 않으면 셀을 더 쪼개도 변화가 같은 비율로 줄어든다고 보고 오차를 추정합니다. 상한이 아니라 추정값입니다. 셀 크기에서 오는 오차만 다루며, 계단 모양 셀과 매끄러운 부품의 차이는 들어 있지 않습니다.
- 메모리나 시간이 너무 많이 들 격자는 이유를 적고 건너뜁니다(`--max-gb`, `--max-seconds`). 4×4×4 격자는 셀이 64배입니다.

## 내 문제 넣기

**코드 없이.** 상자, 원기둥, 구, 닫힌 메시로 나타낼 수 있는 부품이면 [장면 파일](../problems/scenes/)을 복사해 고친 뒤 확인합니다.

```bash
uv run python tools/scene_check.py my_part.yaml
```

**코드로.** 전용 벌점이나 기준 설계가 필요하면 세 가지를 더합니다.

1. `src/trabec/examples/` 의 모듈: 설계 영역, 고정면, 하중 조건, 그 문제에만 필요한 벌점과 기준 설계
2. `src/trabec/examples/__init__.py` 의 `EXAMPLES` 항목
3. `problems/` 의 yaml: 격자 크기, 부피 분율, 방향 불확실성 σ, `k`, 재료값, 문제별 `params`

가장 작은 예제인 외팔보(`src/trabec/examples/cantilever.py`, `problems/cantilever.yaml`)를 복사해 시작합니다.
예제 밖의 모듈은 일반 코드로 남습니다. 예제를 import 하거나 예제의 부품 이름을 쓰지 않으며(`cli` 와
`cloud/` 는 레지스트리 API 만 씀), `tests/test_boundaries.py` 가 이를 확인합니다.

## Modal 에서 돌리기

오래 걸리는 CPU 작업(몇 분 넘는 최적화, 느린 테스트, 벤치마크)은 `cloud/modal_p0.py` 로 Modal 에서 돌립니다.
`cloud` 선택 의존성과 Modal 로그인(`uv run --extra cloud modal setup`)이 필요합니다.

```bash
uv run --extra cloud modal run cloud/modal_p0.py --entry "-m trabec.cli" --common "p0 run problems/cantilever.yaml --out out/run" \
    --gpu none --timeout 540 --spent-usd <ledger total>
uv run --extra cloud modal run cloud/modal_p0.py --entry "-m pytest" --common "-m slow -rfE" --gpu none --cpu 8 \
    --timeout 540 --spent-usd <ledger total>
```

`--spent-usd` 에는 [진행 기록](ledger.md)의 누적 지출을 넣습니다. 이 기록은 `tools/test_remote.py` 만 자동으로 고치므로,
위 명령의 비용(`build/modal/spend.jsonl`)은 직접 옮겨 적습니다. 기본 제한 시간 10분이면 최악 비용이 기본 한도 0.10 USD 를 조금 넘어서 `--timeout 540` 을 줍니다. 실행기는 모든 경우가 시간 제한까지 돌았을 때의
최악 비용을 먼저 계산해서 `--max-usd` 나 누적 예산(`--budget-usd`)을 넘으면 시작하지 않습니다. 결과는
`build/modal/<tag>-<UTC 시각>/` 에 경우별 JSON 과 출력 파일로 돌아옵니다. 자세한 규칙은 `cloud/modal_p0.py` 머리말에 있습니다.

## 영상 만들기

`trabec.viz.record.RunRecorder` 를 최적화 콜백으로 붙이면 단계별 밀도와 이벤트(조건 변경, 평가기 교체, FEM 확인)가
`.npz` 로 남고 `trabec.viz.video.render_video` 가 이를 MP4 나 WebM 으로 만듭니다. 인코더는 라이선스 문제가 없는
libopenh264, libvpx-vp9 만 스스로 고르며 둘 다 없으면 PNG 프레임을 씁니다.

```bash
uv run --group viz python tools/demo_video.py   # 합성 기록으로 만든 8초 영상 두 개: build/video/scene_demo_*.webm
```

합성 기록에는 모든 프레임에 SYNTHETIC 표시가 붙고, 대리모델만 거친 형상에는 UNVERIFIED 표시가 붙습니다.
FEM 확인 증거가 있는 이벤트만 검증된 것으로 보여 줍니다.

## 에이전트 쓰기

```bash
uv run trabec draft "벽에 다는 선반, 5 kg" --out build/shelf.yaml           # 말로 장면 초안 만들기
uv run trabec edit problems/scenes/wall_bracket.yaml "하중을 두 배로" --out build/heavier.yaml
uv run trabec scene confirm build/heavier.yaml --by <이름> --yes            # 사람이 조건을 읽고 확인
uv run trabec p0 run build/heavier.yaml --out build/heavier
```

- `ANTHROPIC_API_KEY` 가 있으면 Claude API(`uv sync --extra agent`)를, 없으면 Claude Code 명령줄을 씁니다. `TRABEC_AGENT_RUNNER=api|claude-code` 와 `TRABEC_AGENT_MODEL` 로 고릅니다.
- `scene confirm` 은 조건을 모두 보여 준 뒤, 직접 터미널에서 다이제스트 앞 8자리를 입력해야 확인을 기록합니다. 조건이 바뀌면 다시 확인해야 합니다.
- 기존 부품을 고치는 데는 쓸 만하지만, 말만으로 만든 새 부품은 고정 방식이나 나사 공간을 빠뜨릴 때가 있습니다. 그림과 조건을 꼭 읽으세요.

**시킨 대로 물리를 세웠나요?** 엔진은 장면이 만들어지는지만 확인합니다. 물리가 맞는지는 `trabec agent-bench` 가 채점합니다.

```bash
uv run trabec agent-bench                                                  # 에이전트를 몇 번 부르는지만 보여 줍니다
uv run trabec agent-bench --live --repeats 3 --out build/agent-bench.jsonl # 실제로 부릅니다: 비용이나 구독 사용량이 듭니다
```

- [문항](../src/trabec/agent/bench_items.yaml)은 초안 14개와 수정 8개입니다. 단위와 방향 함정, 값이 빠진 요청, 엔진이 다루지 않는 물리를 포함합니다. 기댓값은 AI 에이전트가 계산했고 사람이 검토하지 않았습니다. 계산 과정은 문항마다 적혀 있습니다.
- YAML 이 아니라 조립된 문제로 채점합니다. 전체 하중과 작용 위치, 고정면, 재료, 불확실성을 보고, 수정 문항에서는 그대로 두어야 할 것도 모두 확인합니다. 가정을 적었는지, 못 하는 요청을 거절했는지는 낱말로 찾으므로 가장 약한 검사입니다.
- 결과는 분류별 통과율과 95 % 구간으로 나오며, "만들어지지 않음"과 "만들어졌지만 틀림"을 나눠 셉니다. **실제 에이전트로는 아직 돌리지 않아서 성공률은 없습니다.**
