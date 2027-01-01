<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/logo-dark.svg">
  <img alt="trabec" src="docs/media/logo.svg" height="64">
</picture>

# trabec

**불확실한 하중·진동·열을 견디는 3D 부품과 2.5D 수냉 콜드플레이트를 키워 냅니다.**

브라우저, Google Colab, 말 한 줄로 돌리는 오픈소스 PyTorch 위상 최적화 엔진입니다. 이름은 하중을 따라 자라는 뼈 속 그물 조직 *trabecula*(뼈잔기둥)에서 따왔습니다.

[![Release](https://img.shields.io/github/v/release/younghwan91/trabec)](https://github.com/younghwan91/trabec/releases)
[![Stars](https://img.shields.io/github/stars/younghwan91/trabec?style=flat)](https://github.com/younghwan91/trabec/stargazers)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[Quick start](#quick-start) · [쇼케이스](#네-가지-물리-하나의-엔진) · [스튜디오](#브라우저에서-바로-쓰기) · [측정 결과](#측정-결과) · [사용 안내](docs/guide.ko.md) · [English](README.md)

</div>

<p align="center">
  <img alt="드론 프레임이 될 블록에 아홉 가지 하중이 차례로 걸린 뒤, 315단계에 걸쳐 납작한 기준 프레임이 최적화된 프레임으로 바뀌는 과정. 색은 폰 미제스 응력을 나타냄" src="docs/media/drone-loads-to-shape.gif" width="760">
</p>

<p align="center"><sub>실제 315단계 FEM 계산입니다. 6 mm 납작한 기준 프레임에서 24 mm 블록 전체로 자라며, 색은 아홉 하중 조건의 최대 폰 미제스 응력입니다. Reference outline derived from JeNo 5.1 (CC BY 4.0, modified).</sub></p>

<p align="center">
  <b>−62 %</b> 최악 방향 컴플라이언스 · <b>27 → 73 Hz</b> 드론 1차 모드 · <b>−44 %</b> 칩 ΔT (직선 핀 대비, 2.5D 층류) · <b>STL / 3MF</b> 바로 출력
</p>

## Quick start

```bash
git clone https://github.com/younghwan91/trabec && cd trabec
uv run --extra studio trabec studio                                     # 브라우저 UI (계정 없음, CPU·GPU)
uv run trabec p0 run problems/cantilever.yaml --out build/run           # 3D CLI (데스크톱 CPU 약 40초)
uv run python -m trabec.examples.cold_plate --nx 96 --ny 96 --steps 110 # 2.5D 콜드플레이트 + 수밀 STL (T4 약 4.6분)
```

- **설치 없이 쓰기:** [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb) — 무료 T4 GPU에서 실행하고 STL / 3MF를 받습니다.
- **준비물:** Linux 또는 Apple 실리콘 macOS 14+의 [uv](https://docs.astral.sh/uv/). CLI는 `design.stl`, `design.png`, `final.json`을 저장합니다.

## 네 가지 물리, 하나의 엔진

<table>
<tr>
<td width="50%" valign="top"><img alt="96x96 2.5D 수냉 콜드플레이트(120 W, 비대칭 4칩)의 분할 애니메이션. 왼쪽은 유기적인 알루미늄 핀 사이를 흐르는 냉각수 유속과 유선, 오른쪽은 64.5 K에서 26.3 K까지 내려가는 베이스플레이트 ΔT 히트맵" src="docs/media/coldplate-cht.gif" width="100%"><br><sub><b>2.5D 수냉 콜드플레이트 (층류 CHT).</b> 96×96, 4칩 120 W (Re ≈ 320). 평균 <b>26.3 K</b>: 개방 유로(64.5 K) 대비 −59 %, 최적 직선 핀(47.1 K) 대비 −44 %, Δp 11.5 Pa.</sub></td>
<td width="50%" valign="top"><img alt="공랭 방열판(1.0 mm 셀 55,296개)을 3D로 돌린 정상상태 온도 히트맵. 파란 방사형 핀 끝(1.7 K)에서 붉은 칩 중심(4.6 K)까지의 온도 분포를 표시" src="docs/media/fin-heatmap.gif" width="100%"><br><sub><b>3D 공랭 크라운 (Robin BC).</b> 55,296셀 (1.0 mm, 무료 Colab T4). T = 0 벽 없이 가정한 h_conv = 500 W/(m²·K)로 방열 (CFD 아님). 10 W 기준 ΔT 1.7–4.6 K.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="첫 번째 진동 모드로 휘는 드론 프레임 두 개. 납작한 쪽은 느리게, 최적화한 쪽은 훨씬 빠르게 움직임" src="docs/media/vibration.gif" width="100%"><br><sub><b>진동 (자유 물체 모드).</b> 같은 질량, 공중 자유 상태: 납작한 프레임 27 Hz vs 최적화 73 Hz (<a href="docs/results/README.md#how-much-is-depth">대부분 높이 덕</a>, 리브 63 Hz는 약 2배 더 휨). 21배 슬로모션.</sub></td>
<td width="50%" valign="top"><img alt="부피 20%의 73,728셀 벽 브래킷(1.25 mm) 두 개를 나란히 돌린 모습: 결정론적 설계(σ = 0°, 슬레이트)와 흔들리는 하중용 강건 설계(σ = 30°, 코발트)" src="docs/media/bracket-pair.gif" width="100%"><br><sub><b>강건 탄성 (σ = 0° vs 30°).</b> 73,728셀 벽 브래킷 (1.25 mm, 부피 20%). 같은 질량, 오른쪽은 흔들리는 하중 대비 설계.</sub></td>
</tr>
</table>

<p align="center">
  <img alt="120 W 공통 0-74 K 스케일 베이스플레이트 온도 비교 3분할 이미지: 개방 유로(64.5 K, 4.3 Pa), 최적 얇은 직선 핀 n=11(47.1 K, 6.9 Pa), 2.5D 혈관형 위상 최적화(26.3 K, 11.5 Pa)" src="docs/media/coldplate-compare.png" width="760">
</p>

<p align="center"><sub>동일 유량·채널 높이(2.0 mm)·120 W 4칩 발열 조건(공통 0–74 K 스케일).</sub></p>

<details>
<summary><b>시각 자료 더 보기</b> — 수밀 3D 콜드플레이트 STL, 열 단면, 브래킷 단면, 응력 턴테이블</summary>

<table>
<tr>
<td width="50%" valign="top"><img alt="베이스플레이트 ΔT 색상을 입힌 수밀 3D 압출 수냉 콜드플레이트 STL(삼각형 41,956개, 60x60x3.5 mm) 회전 턴테이블" src="docs/media/coldplate-3d.gif" width="100%"><br><sub><b>수밀 3D 콜드플레이트 STL.</b> 삼각형 41,956개, <code>watertight=True</code>, 9,002 mm³ (높이 2.6× 표시).</sub></td>
<td width="50%" valign="top"><img alt="55,296셀 공랭 방열판(1.0 mm)을 가로지르는 단면 온도 히트맵. 붉은 칩 중심부에서 오목한 깔때기를 거쳐 파란 방사형 핀 끝으로 식는 내부 분포 표시" src="docs/media/fin-cutaway.gif" width="100%"><br><sub><b>공랭 코어 단면.</b> 중심부 4.5 K에서 바깥 날개 1.8 K까지의 x–z 온도 구배.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="73,728셀 벽 브래킷(1.25 mm)을 가로지르는 움직이는 단면도. 주황빛 절단면이 속이 빈 아치와 볼트 구멍, 핀 구멍을 보여 줌" src="docs/media/beam-section.gif" width="100%"><br><sub><b>벽 브래킷 단면.</b> 속 빈 아치·볼트 구멍·핀 구멍 (73,728셀, 1.25 mm).</sub></td>
<td width="50%" valign="top"><img alt="천천히 도는 최적화된 드론 프레임. 팔은 초록색에서 빨간색, 모터 자리는 파란색" src="docs/media/stress-turntable.gif" width="100%"><br><sub><b>드론 응력 턴테이블.</b> 아홉 하중 조건 최대 폰 미제스 응력 (0–6 MPa+).</sub></td>
</tr>
</table>

<sub>납작한 프레임: Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded).</sub>

</details>

## 브라우저에서 바로 쓰기

<table>
<tr>
<td width="50%" valign="top"><img alt="trabec studio의 실행 화면에서 9,216셀 다리 상판(2.5 mm)이 차량 하중 세 곳과 옆바람 아래 아치형으로 자라며 목적함수 곡선이 5.7%까지 내려가는 화면" src="docs/media/studio-run.gif" width="100%"><br><sub><b>자라는 과정 보기.</b> 9,216셀 다리 상판 (무료 Colab T4에서 196단계). 끝나기 전에는 결과가 아님을 표시합니다.</sub></td>
<td width="50%" valign="top"><img alt="trabec studio의 결과 화면에서 고해상도 벽 브래킷(1.25 mm 셀 73,728개)을 3D로 돌린 뒤, 오른쪽 패널의 Vibration에서 화살표를 숨기고 슬레이트-시안-앰버-코랄 색으로 1,633 Hz 1차 진동 모드를 재생하는 화면" src="docs/media/studio-result.gif" width="100%"><br><sub><b>결과 확인 · 진동 재생.</b> 73,728셀 벽 브래킷 3D 회전과 1,633 Hz 1차 모드 재생 화면.</sub></td>
</tr>
</table>

- **내 컴퓨터에서 오프라인으로.** 계정·클라우드 비용 없이 영어·한국어 화면, CPU·[NVIDIA GPU](docs/guide.ko.md#gpu-쓰기)를 지원합니다.
- **상자·STL·기본 예제 8개.** 힘·지지·열·채움·비움 영역을 부품 위에 바로 배치합니다.
- **검증 게이트 · 슬라이서 연동.** 수렴하지 않은 실행은 수치와 STL을 내지 않으며, 완성본은 Bambu Studio, OrcaSlicer, PrusaSlicer, UltiMaker Cura에서 바로 열립니다(STL / 3MF).

## 말 한 줄로 부품 고치기

```bash
uv run trabec edit problems/scenes/wall_bracket.yaml "볼트 구멍을 5 mm 아래로" --out build/bracket.yaml
```

<p align="center">
  <img alt="볼트 받침 네 개와 공구 공간이 5 mm 아래로 옮겨지기 전과 뒤의 벽 브래킷 장면. 원래 자리는 회색 윤곽으로 남아 있음" src="docs/media/agent-edit.png" width="600">
</p>

**에이전트가 제안하고, 엔진이 검증하며, 사람이 확인합니다.** 바뀐 항목과 전후 그림을 함께 보여 주고 만들 수 없는 장면은 거절합니다. `ANTHROPIC_API_KEY`(`uv sync --extra agent`)나 Claude Code CLI를 씁니다([설정](docs/guide.ko.md#에이전트-쓰기)).

## 측정 결과

| 벤치마크 | 비교 기준 | 최적화 결과 | 주의사항 |
|---|---|---|---|
| **외팔보** (최악 5 % 컴플라이언스) | 예상 방향만 고려 | **−23 %** (σ=15°) · **−51 %** (σ=30°) | 시작점 9개, 2.5 mm; 4배 격자 유지(−49 %) |
| **벽 브래킷** (최악 5 % 컴플라이언스) | 예상 방향만 고려 | **−38 %** (σ=15°) · **−62 %** (σ=30°) | 시작점 9개, 2.5 mm; 4배 격자 유지(−62 %) |
| **드론 프레임** (1차 모드, 같은 질량) | 납작한 프레임 27 Hz | **73 Hz** (리브: 63 Hz) | [대부분 높이 덕](docs/results/README.md#how-much-is-depth); 약 2배 덜 휨 |
| **2.5D 콜드플레이트** (120 W, 4칩) | 개방 64.5 K · 핀 47.1 K (`n=11`) | **26.3 K** 평균 · **35.0 K** 피크 | Δp 11.5 Pa vs 4.3 / 6.9 Pa, 층류 |

σ = 30° 이득의 대부분은 옆 하중을 고려한 데서 나오며, 정확한 σ 폭의 추가 이득은 [아직 결론이 나지 않았습니다](docs/results/ablation/README.md#does-knowing-σ-help). 측정 방법과 실패 사례는 [결과 문서](docs/results/README.md)에 있습니다.

## 예제

| 물리 | 예제 | 경계 조건 | 불확실성 / 비교 기준 |
|---|---|---|---|
| 탄성 | [외팔보](problems/cantilever.yaml) | 한쪽 벽 고정 | 끝단 하중 방향 |
| 탄성 | [벽 브래킷](problems/wall_bracket.yaml) | 볼트 받침 4곳 고정 | 매단 하중 흔들림 |
| 탄성 | [다리 상판](problems/bridge_deck.yaml) | 양끝 지지 | 옆바람; 차량 위치 3곳 |
| 탄성 | [드론 프레임](problems/drone_frame.yaml) | 자유 물체(관성력 평형) | 추락 방향; 먼저 닿는 발 |
| 열전도 + 대류 | [핀 방열판](problems/fin_sink.yaml) | 표면 대류(Robin BC, T = 0 벽 없음) | 뜨거운 지점 위치 |
| 열전도 | [방열판](problems/heat_sink.yaml) | T = 0 냉각 막대 전도 | 뜨거운 지점 위치 |
| 2.5D CHT | [콜드플레이트](src/trabec/examples/cold_plate.py) | 층류 Stokes–Brinkman + STL | 개방 유로·직선 핀(`n=11`) |
| 열탄성 | [가열 브래킷](problems/heated_bracket.yaml) | 열변형률 + 자중 | 발열량 |

상자·원기둥·구·닫힌 메시 부품은 코드 없이 [장면 파일](problems/scenes/)로 바로 돌릴 수 있습니다.

## 결과를 믿기 전에

- **개념 검증 단계입니다.** 실물 시험과 맞춰 본 적이 없으며, 하중과 재료값은 대부분 `assumed` 가정값입니다.
- **더 뻣뻣하다고 더 강하지 않습니다.** 목적은 강성입니다. 복셀 응력은 격자 크기에 따라 달라지므로 강도 판정이 아닙니다([드론 프레임](docs/results/README.md#drone-frame-at-equal-mass)).
- **모든 예제가 통과하지는 않았습니다.** 다리 상판은 불확실성 이득 기준을 통과하지 못했습니다([결과](docs/results/README.md)).
- **난류 CFD·3D Navier–Stokes는 풀지 않습니다.** `fin_sink`는 일정 `h_conv` 가정 모델이고, `cold_plate`는 가정한 `h_floor`(`Nu = 5.385`)를 쓰는 정상·층류·일정 물성 Stokes–Brinkman 모델입니다(난류·관성항·부력·비등 없음).

<details>
<summary><b>동작 원리</b> — 솔버 가속과 기반 기법</summary>

- **표본 없는 하중 불확실성.** 기저 하중 그람 행렬로 컴플라이언스 평균 + k·표준편차를 식으로 바로 구합니다.
- **행렬프리 PyTorch FEM.** CPU·CUDA multigrid 전처리 CG([설정](docs/guide.ko.md#gpu-쓰기)), `torch.matmul` 요소 연산(`wall_bracket` 2.14× 가속: 15.63 s → 7.29 s), sparse-tap self-adjoint 3D 밀도 필터(`r = 3 h`에서 12.4× 가속: 79.6 ms → 6.4 ms, 최대 오차 3.1 × 10⁻¹⁵).
- **기반 기법.** SIMP(밀도 필터·투영), [MMA](https://doi.org/10.1002/nme.1620240207), 해석적 컴플라이언스 모멘트([Guest와 Igusa, 2008](https://doi.org/10.1016/j.cma.2008.04.009); [Dunning과 Kim, 2013](https://doi.org/10.2514/1.J052183)), 정규화 Borrvall–Petersson Stokes–Brinkman 유동.

</details>

## 문서

| 문서 | 내용 |
|---|---|
| [사용 안내](docs/guide.ko.md) | 스튜디오 시연, 연구용 대시보드, Colab, 명령줄, 장면 파일, 에이전트, Modal, 영상 |
| [Colab 노트북](notebooks/trabec_quickstart.ipynb) | 무료 T4 GPU·CPU에서 3D 예제 실행 및 STL / 3MF 내보내기 |
| [결과](docs/results/README.md) | 측정 방법, 수치, 실패한 기준(영어) |
| [기준 형상](problems/reference/README.md) | 드론 비교 형상의 출처와 라이선스 |

## 기여

연구나 하드웨어 작업에 도움이 되셨다면 저장소에 **Star**를 눌러 주시거나 [Issues](https://github.com/younghwan91/trabec/issues)에 만든 형상을 공유해 주세요. PR은 `develop` 대상으로 받으며, `uv run ruff check .`와 `uv run pytest -n auto -m "not fem and not gpu and not slow"`를 먼저 돌려 주세요.

## 라이선스

MIT — [LICENSE](LICENSE). 드론 기준 형상은 CC BY 4.0입니다([출처](problems/reference/README.md)).
