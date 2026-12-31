<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/logo-dark.svg">
  <img alt="trabec" src="docs/media/logo.svg" height="64">
</picture>

# trabec

**불확실한 하중, 진동, 열을 고려한 3D 부품과 2.5D 수냉 콜드플레이트를 브라우저나 말 한 줄로 키워 냅니다.**

해석적 하중 불확실성, 표면 대류(Robin BC), 2.5D 층류 Stokes–Brinkman CHT, 검증된 물리 에이전트를 갖춘 PyTorch 행렬프리 복셀 위상 최적화 엔진입니다. 이름은 하중을 따라 자라는 뼈 속 그물 조직 *trabecula*(뼈잔기둥)에서 따왔습니다.

[![Release](https://img.shields.io/github/v/release/younghwan91/trabec)](https://github.com/younghwan91/trabec/releases)
[![CI](https://github.com/younghwan91/trabec/actions/workflows/ci.yml/badge.svg)](https://github.com/younghwan91/trabec/actions/workflows/ci.yml)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb)
[![Python](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[Colab T4로 열기](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb) · [쇼케이스](#쇼케이스) · [스튜디오](#브라우저에서-내-부품-돌리기) · [사용 안내](docs/guide.ko.md) · [결과](docs/results/README.md) · [English](README.md)

</div>

<p align="center">
  <img alt="드론 프레임이 될 블록에 아홉 가지 하중이 차례로 걸린 뒤, 315단계에 걸쳐 납작한 기준 프레임이 최적화된 프레임으로 바뀌는 과정. 색은 폰 미제스 응력을 나타냄" src="docs/media/drone-loads-to-shape.gif" width="760">
</p>

<p align="center"><sub>실제 315단계 FEM 계산입니다. 6 mm 납작한 기준 프레임에서 시작해 높이 24 mm 블록 전체로 자랍니다. 색은 아홉 하중 조건 가운데 가장 큰 폰 미제스 응력입니다.<br>
Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded). 표시는 매끄럽게 다듬어 그렸습니다.</sub></p>

<p align="center">
  <b>−62 %</b> 최악 방향 컴플라이언스 (<code>wall_bracket</code>, σ=30°) · <b>27 → 73 Hz</b> 드론 1차 모드 (같은 질량, 대부분 높이 덕) · <b>−44 %</b> 칩 ΔT (최적 직선 핀 대비 2.5D 콜드플레이트, 층류) · <b>STL / 3MF</b> 바로 출력
</p>

## Quick start

| 로컬 스튜디오 (UI) | Google Colab (설치 없음) | 명령줄 (CLI) |
|---|---|---|
| `git clone https://github.com/younghwan91/trabec && cd trabec`<br>`uv run --extra studio trabec studio` | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb)<br>무료 T4 GPU · STL/3MF 내보내기 | `uv run trabec p0 run problems/cantilever.yaml --out build/run`<br>데스크톱 CPU 약 40초 |

로컬 실행에는 [uv](https://docs.astral.sh/uv/)가 필요합니다(Linux, Apple 실리콘 macOS 14 이상). 스튜디오는 계정·클라우드 없이 내 컴퓨터에서 열리며, CLI는 `design.stl`, `design.png`, `final.json`을 저장합니다.

## 쇼케이스

### 2.5D CFD · 공액열전달 (층류)

<table>
<tr>
<td width="50%" valign="top"><img alt="96x96 2.5D 수냉 콜드플레이트(120 W, 비대칭 4칩)의 분할 애니메이션. 왼쪽은 유기적인 알루미늄 핀 사이를 흐르는 냉각수 유속과 유선, 오른쪽은 64.5 K에서 26.3 K까지 내려가는 베이스플레이트 ΔT 히트맵" src="docs/media/coldplate-cht.gif" width="100%"><br><sub><b>수냉 콜드플레이트 (Stokes–Brinkman CHT).</b> 96×96 셀(60×60×3.5 mm, 4칩 120 W, Re ≈ 320 층류). 왼쪽은 냉각수 속도와 유선, 오른쪽은 0–74 K 공통 스케일의 베이스플레이트 ΔT입니다. 0/1 절단 결과는 평균 26.3 K(개방 유로 64.5 K 대비 <b>−59 %</b>, 최적 직선 핀 47.1 K 대비 <b>−44 %</b>), Δp 11.5 Pa입니다.</sub></td>
<td width="50%" valign="top"><img alt="베이스플레이트 ΔT 색상을 입힌 수밀 3D 압출 수냉 콜드플레이트 STL(삼각형 41,956개, 60x60x3.5 mm) 회전 턴테이블" src="docs/media/coldplate-3d.gif" width="100%"><br><sub><b>수밀 3D 압출 STL.</b> 2.5D 고체 마스크를 1.5 mm 베이스플레이트 위에 그대로 압출한 모델입니다(삼각형 41,956개, <code>watertight=True</code>, 9,002 mm³). 가독성을 위해 높이(z)는 2.6×로 표시했습니다. 층류 h_floor 가정(Nu = 5.385)이며 난류 RANS·3D Navier–Stokes가 아닙니다.</sub></td>
</tr>
</table>

<p align="center">
  <img alt="120 W 공통 0-74 K 스케일 베이스플레이트 온도 비교 3분할 이미지: 개방 유로(64.5 K, 4.3 Pa), 최적 얇은 직선 핀 n=11(47.1 K, 6.9 Pa), 2.5D 혈관형 위상 최적화(26.3 K, 11.5 Pa)" src="docs/media/coldplate-compare.png" width="760">
</p>

<p align="center"><sub>동일 유량·채널 높이(2.0 mm)·120 W 4칩 발열 조건(공통 0–74 K 스케일). 재현 명령: <code>uv run python -m trabec.examples.cold_plate --nx 96 --ny 96 --steps 110 --out build/coldplate</code></sub></p>

### 열전도 · 공랭 대류 (Thermal &amp; Convection)

<table>
<tr>
<td width="50%" valign="top"><img alt="공랭 방열판(1.0 mm 셀 55,296개)을 3D로 돌린 정상상태 온도 히트맵. 파란 방사형 핀 끝(1.7 K)에서 붉은 칩 중심(4.6 K)까지의 온도 분포를 표시" src="docs/media/fin-heatmap.gif" width="100%"><br><sub><b>공랭 터빈 크라운 (Robin BC).</b> 55,296셀 방열판(1.0 mm, 무료 Colab T4에서 242단계 수렴). 고정 T = 0 냉각면 없이, 가정한 일정 대류계수 h_conv = 500 W/(m²·K)로 노출된 고체-공기 경계면에서 열을 방출합니다(CFD 아님). 색은 10 W 기준 외기 대비 ΔT(1.7–4.6 K)입니다.</sub></td>
<td width="50%" valign="top"><img alt="55,296셀 공랭 방열판(1.0 mm)을 가로지르는 단면 온도 히트맵. 붉은 칩 중심부에서 오목한 깔때기를 거쳐 파란 방사형 핀 끝으로 식는 내부 분포 표시" src="docs/media/fin-cutaway.gif" width="100%"><br><sub><b>열 코어 내부 단면.</b> 같은 55,296셀 방열판(1.0 mm)의 x–z 온도 단면 스윕입니다. 붉은 칩 중심(4.5 K)에서 바깥 냉각 날개(1.8 K)까지의 열 구배를 볼 수 있으며, 오른쪽 빨간 선이 절단 위치입니다.</sub></td>
</tr>
</table>

### 구조 · 탄성 (Elasticity)

<table>
<tr>
<td width="50%" valign="top"><img alt="천천히 도는 최적화된 드론 프레임. 팔은 초록색에서 빨간색, 모터 자리는 파란색" src="docs/media/stress-turntable.gif" width="100%"><br><sub><b>응력.</b> 최적화한 드론 프레임입니다. 아홉 하중 조건의 최대 폰 미제스 응력을 0(파란색)~6 MPa 이상(빨간색)으로 표시합니다.</sub></td>
<td width="50%" valign="top"><img alt="첫 번째 진동 모드로 휘는 드론 프레임 두 개. 납작한 쪽은 느리게, 최적화한 쪽은 훨씬 빠르게 움직임" src="docs/media/vibration.gif" width="100%"><br><sub><b>진동.</b> 같은 질량, 공중 자유 상태의 1차 고유 진동수: 납작한 프레임 27 Hz vs 최적화 73 Hz(<a href="docs/results/README.md#how-much-is-depth">대부분 높이 덕</a>, 단순 리브 63 Hz는 약 2배 더 휨). 21배 슬로모션. <a href="docs/results/README.md#natural-frequencies">수치</a></sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="부피 20%의 73,728셀 벽 브래킷(1.25 mm) 두 개를 나란히 돌린 모습: 결정론적 설계(σ = 0°, 슬레이트)와 흔들리는 하중용 강건 설계(σ = 30°, 코발트)" src="docs/media/bracket-pair.gif" width="100%"><br><sub><b>같은 재료, 다른 답.</b> 73,728셀 벽 브래킷(1.25 mm, 부피 20%). 왼쪽은 수직 하중(σ = 0°), 오른쪽은 흔들리는 하중(σ = 30°).</sub></td>
<td width="50%" valign="top"><img alt="73,728셀 벽 브래킷(1.25 mm)을 가로지르는 움직이는 단면도. 주황빛 절단면이 속이 빈 아치와 볼트 구멍, 핀 구멍을 보여 줌" src="docs/media/beam-section.gif" width="100%"><br><sub><b>구조 내부 단면.</b> 73,728셀 벽 브래킷(1.25 mm)의 움직이는 단면입니다. 코랄색 절단면으로 볼트 구멍·핀 구멍·속 빈 아치가 보입니다.</sub></td>
</tr>
</table>

<sub>납작한 프레임: Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded).</sub>

## 브라우저에서 내 부품 돌리기

<table>
<tr>
<td width="50%" valign="top"><img alt="trabec studio의 실행 화면에서 9,216셀 다리 상판(2.5 mm)이 차량 하중 세 곳과 옆바람 아래 아치형으로 자라며 목적함수 곡선이 5.7%까지 내려가는 화면" src="docs/media/studio-run.gif" width="100%"><br><sub><b>자라는 모습 보기.</b> 9,216셀 다리 상판(2.5 mm, 무료 Colab T4에서 196단계)이 차량 위치 세 곳과 옆바람을 받아 자라는 과정을 담았습니다. 끝나기 전에는 결과가 아니라고 표시합니다.</sub></td>
<td width="50%" valign="top"><img alt="trabec studio의 결과 화면에서 고해상도 벽 브래킷(1.25 mm 셀 73,728개)을 3D로 돌린 뒤, 오른쪽 패널의 Vibration에서 화살표를 숨기고 슬레이트-시안-앰버-코랄 색으로 1,633 Hz 1차 진동 모드를 재생하는 화면" src="docs/media/studio-result.gif" width="100%"><br><sub><b>결과 확인 · 진동 재생.</b> 73,728셀 벽 브래킷(1.25 mm, 무료 Colab T4)을 3D로 돌려 본 뒤, 화살표를 숨긴 변위 색상으로 1,633 Hz 1차 모드를 재생합니다.</sub></td>
</tr>
</table>

- **내 컴퓨터에서 바로.** 계정·클라우드 없이 영어·한국어 화면을 쓸 수 있고, CPU와 [NVIDIA GPU](docs/guide.ko.md#gpu-쓰기)를 지원합니다.
- **상자나 STL로 시작.** 부품 위에 힘·지지·열·채움·비움을 직접 배치하거나, 스튜디오 기본 예제 여덟 개로 바로 시작합니다.
- **말로 조건 편집.** `ANTHROPIC_API_KEY`(`uv sync --extra agent`)나 Claude Code가 있으면 동의 후 변경 항목을 강조 표시하고 **되돌리기**를 제공합니다.
- **검증 게이트 · 슬라이서 연동.** 수렴하지 않거나 거절된 실행은 수치와 STL을 내지 않습니다. 완성본은 Bambu Studio, OrcaSlicer, PrusaSlicer, UltiMaker Cura로 열거나 3MF로 저장합니다.

<sub>조건 설정, 전도 방열판 실행, 연구용 대시보드 시연은 <a href="docs/guide.ko.md#스튜디오에서-돌리기">사용 안내</a>에 있습니다.</sub>

## 얼마나 좋아지나

예상 방향만 보고 설계한 부품과 비교한 최악 5 % 방향 평균 컴플라이언스 변화입니다(낮을수록 뻣뻣함).

| 부품 | 흔들림 σ = 15° | 흔들림 σ = 30° |
|---|---|---|
| 외팔보 | −23 % [−29, −17] | −51 % [−62, −40] |
| 벽 브래킷 | −38 % [−40, −37] | −62 % [−64, −60] |

무작위 시작점 9개, 95 % 구간, 2.5 mm 격자(`24 × 8 × 8`, `24 × 16 × 24`) 기준입니다. σ = 30° 이득은 [4배 촘촘한 격자에서 다시 풀어도 유지됩니다](docs/results/README.md#do-the-numbers-hold-on-a-finer-mesh)(−49 %, −62 %). **이득의 대부분은 옆 하중을 함께 고려한 데서 나옵니다.** 정확한 σ 폭이 추가로 도움이 되는지는 [아직 결론이 나지 않았습니다](docs/results/ablation/README.md#does-knowing-σ-help).

## 말로 부품 고치기

```bash
uv run trabec edit problems/scenes/wall_bracket.yaml "볼트 구멍을 5 mm 아래로" --out build/bracket.yaml
```

<p align="center">
  <img alt="볼트 받침 네 개와 공구 공간이 5 mm 아래로 옮겨지기 전과 뒤의 벽 브래킷 장면. 원래 자리는 회색 윤곽으로 남아 있음" src="docs/media/agent-edit.png" width="640">
</p>

<p align="center"><sub>고치기 전(왼쪽)과 뒤(오른쪽). 회색 윤곽은 원래 볼트 받침 자리, 주황색은 공구 공간입니다. 아래쪽 받침이 들어가도록 블록 바닥도 5 mm 늘렸습니다.</sub></p>

**에이전트가 제안하고, 엔진이 검증하며, 사람이 확인합니다.**

- 바뀐 항목을 정확히 나열하고 전후 그림을 함께 보여 줍니다.
- 만들 수 없는 장면은 거절하고, 떨어진 하중·지지나 비현실적인 열은 돌려보냅니다.
- `ANTHROPIC_API_KEY`가 있으면 Claude API를, 없으면 Claude Code CLI를 씁니다([설정](docs/guide.ko.md#에이전트-쓰기)).

## 무엇을 하나

- **표본 없는 하중 불확실성.** 기저 하중 그람 행렬로 컴플라이언스의 평균 + k·표준편차를 식으로 바로 구합니다.
- **네 가지 물리.** 3D 탄성, 정상 상태 열전도(선택적 설계 의존 표면 대류·Robin BC 포함), 단방향 열탄성, 2.5D 층류 Stokes–Brinkman + 이층 CHT(`extrude_plate_mesh`로 수밀 3D STL 출력)를 풉니다.
- **행렬프리 PyTorch FEM.** CPU·CUDA multigrid 전처리 CG([설정](docs/guide.ko.md#gpu-쓰기)), `torch.matmul` 요소 연산(`wall_bracket` 2.14× 가속: 15.63 s → 7.29 s), sparse-tap self-adjoint 3D 밀도 필터(`r = 3 h`에서 12.4× 가속: 79.6 ms → 6.4 ms, 최대 오차 3.1 × 10⁻¹⁵)를 씁니다.
- **자유 물체 · 고유 진동수.** 드론 같은 공중 부품용 관성력 평형과 동일 요소 행렬 기반 모드 해석을 지원합니다.
- **절단 후 응력 · 프린트용 메시.** 잘라 낸 0/1 형상의 폰 미제스 응력을 하중 조건별로 계산하고, `trabec export`가 매끄러운 STL/3MF를 냅니다.

기반 기법은 SIMP(밀도 필터·투영), [MMA](https://doi.org/10.1002/nme.1620240207), 해석적 컴플라이언스 모멘트([Guest와 Igusa, 2008](https://doi.org/10.1016/j.cma.2008.04.009), [Dunning과 Kim, 2013](https://doi.org/10.2514/1.J052183))입니다.

## 예제

**구조 · 탄성 (Elasticity)**

| 예제 | 경계 조건 | 불확실한 것 |
|---|---|---|
| [외팔보](problems/cantilever.yaml) | 한쪽 벽 고정 | 끝단 하중의 방향 |
| [벽 브래킷](problems/wall_bracket.yaml) | 볼트 받침 4곳 고정 | 매단 하중의 흔들림 |
| [다리 상판](problems/bridge_deck.yaml) | 양끝 지지 | 옆바람 방향, 차량 위치 세 곳 |
| [드론 프레임](problems/drone_frame.yaml) | 자유 물체(관성력 평형) | 추락 방향, 먼저 닿는 발 |

**열전도 · 공랭 대류 (Thermal &amp; Convection)**

| 예제 | 경계 조건 | 불확실한 것 |
|---|---|---|
| [핀 방열판](problems/fin_sink.yaml) | 열전도 + 표면 대류(Robin BC, T = 0 벽 없음) | 뜨거운 지점의 위치 |
| [방열판](problems/heat_sink.yaml) | T = 0 냉각 막대 순수 열전도 | 뜨거운 지점의 위치 |

**2.5D CFD · 공액열전달 (수밀 3D STL 압출)**

| 예제 | 경계 조건 | 비교 기준 |
|---|---|---|
| [콜드플레이트](src/trabec/examples/cold_plate.py) | 층류 Stokes–Brinkman + 이층 베이스플레이트 CHT (`Re ≈ 320`) | 개방 유로, 최적 얇은 직선 핀(`n = 11`) |

**열탄성 연성 (Thermo-elasticity)**

| 예제 | 경계 조건 | 불확실한 것 |
|---|---|---|
| [가열 브래킷](problems/heated_bracket.yaml) | 열변형률 + 자중 | 발열량 |

상자·원기둥·구·닫힌 메시 부품은 코드 없이 [장면 파일](problems/scenes/)만으로 돌릴 수 있습니다.

## 결과를 믿기 전에

- **개념 검증 단계입니다.** 실물 시험과 맞춰 본 적이 없습니다.
- **가정값 주의.** 하중과 재료값은 대부분 `assumed`로 표시된 가정값입니다.
- **더 뻣뻣하다고 더 강하지 않습니다.** 목적은 강성입니다. 복셀 응력은 격자와 가정 하중에 따라 달라지므로 강도 판정이 아닙니다([드론 프레임](docs/results/README.md#drone-frame-at-equal-mass)).
- **모든 예제가 통과한 것은 아닙니다.** 다리 상판은 불확실성 이득 기준을 통과하지 못했습니다([결과](docs/results/README.md)).
- **난류 CFD, 3D Navier–Stokes, 소성, 접촉, 피로는 풀지 않습니다.** 표면 대류(`fin_sink`)는 일정 `h_conv`를 가정한 모델입니다(CFD 아님). 2.5D 수냉 콜드플레이트(`cold_plate`)는 Hele-Shaw 마찰과 가정한 층류 바닥 대류계수 `h_floor`(`Nu = 5.385`)를 쓰는 정상·층류·일정 물성 Stokes–Brinkman 모델이며 난류·관성항·부력·비등은 다루지 않습니다.

## 문서

| 문서 | 내용 |
|---|---|
| [사용 안내](docs/guide.ko.md) | 스튜디오 시연, 연구용 대시보드, Google Colab, 명령줄, 장면 파일, 에이전트, Modal, 영상 |
| [Colab 노트북](notebooks/trabec_quickstart.ipynb) | 무료 T4 GPU·CPU에서 예제 실행 및 STL/3MF 내보내기 |
| [결과](docs/results/README.md) | 측정 방법, 수치, 실패한 기준(영어) |
| [기준 형상](problems/reference/README.md) | 드론 비교 형상의 출처와 라이선스 |

## 기여

이슈나 `develop` 대상 PR을 환영합니다. 먼저 `uv run ruff check .`와 `uv run pytest -n auto -m "not fem and not gpu and not slow"`를 돌려 주세요.

## 라이선스

MIT — [LICENSE](LICENSE). 드론 기준 형상은 CC BY 4.0입니다([출처](problems/reference/README.md)).
