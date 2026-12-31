<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/logo-dark.svg">
  <img alt="trabec" src="docs/media/logo.svg" height="64">
</picture>

# trabec

**힘이 예상과 다른 방향에서 와도 덜 휘는 3D 부품을 키워 냅니다.**

하중의 불확실성을 처음부터 계산에 넣는 복셀 위상 최적화 엔진입니다. 말로 설명하면 에이전트가 물리 조건을 잡아 줍니다.
이름은 하중을 따라 자라는 뼈 속 그물 조직, *trabecula*(뼈잔기둥)에서 따왔습니다.

[![Release](https://img.shields.io/github/v/release/younghwan91/trabec)](https://github.com/younghwan91/trabec/releases)
[![CI](https://github.com/younghwan91/trabec/actions/workflows/ci.yml/badge.svg)](https://github.com/younghwan91/trabec/actions/workflows/ci.yml)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb)
[![Python](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[스튜디오](#브라우저에서-내-부품-돌리기) · [Colab](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb) · [사용 안내](docs/guide.ko.md) · [결과](docs/results/README.md) · [English](README.md)

</div>

<p align="center">
  <img alt="드론 프레임이 될 블록에 아홉 가지 하중이 차례로 걸린 뒤, 315단계에 걸쳐 납작한 기준 프레임이 최적화된 프레임으로 바뀌는 과정. 색은 폰 미제스 응력을 나타냄" src="docs/media/drone-loads-to-shape.gif" width="720">
</p>

<p align="center"><sub>실제 계산이며 315단계 모두 FEM으로 풀었습니다. 두께 6 mm의 납작한 프레임에서 시작해, 높이 24 mm의 블록 전체를 쓸 수 있습니다. 색은 아홉 하중 조건 가운데 가장 큰 폰 미제스 응력이며, 추락 하중은 평균 각도로 계산했습니다.<br>
이 페이지의 그림은 표면을 매끄럽게 다듬어 그렸습니다.<br>
Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded)</sub></p>

## Quick start

```bash
git clone https://github.com/younghwan91/trabec && cd trabec
uv run --extra studio trabec studio
```

브라우저에 **trabec studio**가 열립니다. 부품을 골라 하중을 바꾸고, 형상이 자라는 모습을 보고, STL을 내려받습니다. [uv](https://docs.astral.sh/uv/)가 필요합니다. Linux와 Apple 실리콘 Mac(macOS 14 이상)에서 돕니다.

명령줄로도 됩니다. 아래 명령은 외팔보를 최적화하고, 재료가 있는 칸과 없는 칸으로 자른 뒤 그 형상을 다시 풉니다. 데스크톱 CPU에서 40초쯤 걸립니다.

```bash
uv run trabec p0 run problems/cantilever.yaml --out build/run
```

`design.stl`, `design.png`와 다시 푼 수치가 담긴 `final.json`이 나옵니다.

로컬 설치 없이 무료 T4 GPU로 바로 돌려보려면 Google Colab을 여세요: [Open in Colab](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb) ([노트북](notebooks/trabec_quickstart.ipynb)).

<p align="center">
  <img alt="왼쪽은 벽에 고정된 상자와 좌우로 흔들릴 수 있는 끝단 하중, 오른쪽은 그 상자에서 깎아 낸 속이 빈 보" src="docs/media/cantilever-fem-design.png" width="720">
</p>

<p align="center"><sub>왼쪽은 재료 블록과 고정된 벽, 흔들릴 수 있는 끝단 하중(σ = 30°)입니다. 오른쪽은 이 명령이 찾은 형상입니다.</sub></p>

## 브라우저에서 내 부품 돌리기

<table>
<tr>
<td width="50%" valign="top"><img alt="trabec studio에서 길이 120 mm 상자를 만들고, 힘 도구로 윗면에 하중을 하나 더 놓아 화살표 옆에 250 N을 적고, 비움 도구로 부품에 구멍을 내는 화면" src="docs/media/studio-own.gif" width="100%"><br><sub><b>내 부품 만들기.</b> 상자의 크기를 정하거나 STL을 열고, 도구를 골라 부품을 누르면 힘, 지지, 구멍이 놓입니다. 힘의 크기는 화살표 옆에서 바로 적습니다.</sub></td>
<td width="50%" valign="top"><img alt="trabec studio에서 벽 브래킷을 고르고 하중을 100 N에서 250 N으로, 흔들림을 30도에서 50도로 바꾸자 3D 미리보기가 따라 바뀌고, 조건 요약이 담긴 확인 창이 열리는 화면" src="docs/media/studio-conditions.gif" width="100%"><br><sub><b>조건 정하기.</b> 부품을 고르고 하중과 방향의 흔들림을 바꾼 뒤, 확인하기 전에 엔진이 계산할 조건을 읽습니다. 기다리는 시간은 잘라 냈습니다.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="trabec studio의 실행 화면에서 9,216셀 다리 상판(2.5 mm)이 차량 하중 세 곳과 옆바람 아래 아치형으로 자라며 목적함수 곡선이 5.7%까지 내려가는 화면" src="docs/media/studio-run.gif" width="100%"><br><sub><b>자라는 모습 보기.</b> 9,216셀 다리 상판(2.5 mm, 무료 Colab T4에서 196단계)이 차량 위치 세 곳과 옆바람을 받아 자라는 과정을 고르게 줄였습니다. 끝날 때까지는 결과가 아니라고 표시합니다.</sub></td>
<td width="50%" valign="top"><img alt="trabec studio의 결과 화면에서 고해상도 벽 브래킷(1.25 mm 셀 73,728개)을 3D로 돌린 뒤, 오른쪽 패널의 Vibration에서 화살표를 숨기고 슬레이트-시안-앰버-코랄 색으로 1,633 Hz 1차 진동 모드를 재생하는 화면" src="docs/media/studio-result.gif" width="100%"><br><sub><b>결과 보기.</b> 73,728셀 벽 브래킷(1.25 mm, 무료 Colab T4 계산)을 3D로 돌려 본 뒤, 화살표를 숨긴 깔끔한 변위 색상으로 1,633 Hz 1차 진동 모드를 재생합니다.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="trabec studio의 실행 화면에서 16,384셀 방열판(1.25 mm)이 가열 바닥과 이동하는 핫스팟, 차가운 막대 두 개 사이에 가지형 핀을 키워 목적함수 곡선이 4.8%까지 내려가는 화면" src="docs/media/studio-heat.gif" width="100%"><br><sub><b>열 문제도 같은 방식입니다.</b> 16,384셀 방열판(1.25 mm, 무료 Colab T4에서 186단계)이 칩과 차가운 막대 두 개 사이에 가지형 핀을 키웁니다. 고르게 줄였습니다.</sub></td>
<td width="50%" valign="top"><img alt="연구용 대시보드에서 예제 실행 다섯 개의 목록, 목적함수 곡선이 내려가는 다리 상판 실행의 기록, 포인터로 돌려 보는 3D 형상이 차례로 나오는 화면" src="docs/media/dashboard.gif" width="100%"><br><sub><b>여러 실행 비교하기.</b> 따로 띄우는 연구용 대시보드입니다. 예제 실행 목록, 한 실행의 수렴 곡선, 하중을 함께 그린 형상을 보여 줍니다. <a href="docs/guide.ko.md#연구용-대시보드">띄우는 법</a></sub></td>
</tr>
</table>

<sub>녹화한 다리 상판, 벽 브래킷, 방열판은 예제 파일을 실제로 계산한 것입니다. 명령줄에서 시작한 계산을 스튜디오 화면으로 보여 줍니다.</sub>

- **모두 내 컴퓨터에서 돕니다.** 계정도 클라우드도 필요 없고, 계산에 돈이 들지 않습니다. [NVIDIA GPU](docs/guide.ko.md#gpu-쓰기)도 쓸 수 있습니다. 업데이트 확인과 말로 조건 채우기를 직접 쓸 때만 바깥으로 요청합니다.
- **내 부품으로 시작할 수 있습니다.** 원하는 크기의 상자나 STL에서 시작해, 잡아 줄 곳과 힘을 받을 곳을 부품 위에 직접 표시합니다. 처음이라면 예제 여덟 개를 써 보세요.
- **말로 조건을 채울 수 있습니다.** 본인 계정의 `ANTHROPIC_API_KEY`(`uv sync --extra agent`)나 Claude Code가 있으면 아래 입력 칸에서 조건을 바꿉니다. 처음 보낼 때 동의를 받고, 바뀐 항목과 짐작한 것을 보여 주며, 한 번에 되돌릴 수 있습니다.
- **확인한 뒤에 계산합니다.** 스튜디오가 조건을 모두 보여 주고, 확인하면 형상이 자라는 과정을 보여 줍니다. 수렴하지 않았거나 거절된 실행은 그렇다고 알리고, 수치와 STL을 내지 않습니다.
- **슬라이서로 바로 열고 화면에서 업데이트합니다.** 완성된 부품을 Bambu Studio, OrcaSlicer, PrusaSlicer, UltiMaker Cura로 열거나 3MF로 내려받을 수 있습니다. 위쪽의 **업데이트**를 누르면 고친 파일이 없는 `main` 저장소를 최신 릴리스로 올립니다.

화면은 영어로 열리며 한국어로 바꿀 수 있습니다.

## 무엇을 하나

- **표본 없이 계산하는 하중 불확실성.** 하중을 몇 개의 기저 하중으로 나타내, 컴플라이언스의 평균과 표준편차를 식으로 바로 구합니다. 목적함수는 하중 조건마다 평균 + k·표준편차입니다.
- **세 가지 물리.** 탄성, 정상 상태 열전도(선택적 설계 의존 표면 대류·Robin BC 포함), 단방향 열탄성을 풉니다.
- **행렬을 만들지 않는 FEM.** PyTorch로 짠 multigrid 전처리 CG이며 CPU와 CUDA에서 돕니다([설정](docs/guide.ko.md#gpu-쓰기)). 요소 연산을 `torch.matmul`로 바꿔 `wall_bracket` 최적화 시간을 2.14배 줄였습니다(15.63 s → 7.29 s, 목적함수 동일).
- **공중에 뜬 부품.** 날고 있는 드론에는 고정된 벽이 없습니다. 입력한 질량의 관성력으로 하중을 평형시킵니다.
- **고유 진동수.** 같은 요소 행렬로 모드 해석을 합니다.
- **최종 형상의 응력.** 탄성 문제에서는 잘라 낸 형상의 폰 미제스 응력을 하중 조건마다 알려 줍니다.
- **3D 프린트용 출력.** `trabec export`가 매끄러운 STL이나 3MF를 만듭니다.

바탕이 되는 방법은 이미 알려진 것들입니다. 밀도 필터와 투영을 쓰는 SIMP, [MMA](https://doi.org/10.1002/nme.1620240207), 불확실한 하중에서 컴플라이언스의 평균과 분산을 다루는 방법([Guest와 Igusa, 2008](https://doi.org/10.1016/j.cma.2008.04.009), [Dunning과 Kim, 2013](https://doi.org/10.2514/1.J052183))을 씁니다.

## 얼마나 좋아지나

같은 브래킷을 같은 양의 재료로 만들어도 답이 달라집니다.

<p align="center">
  <img alt="벽 브래킷 설계 두 개: 똑바로 매달린 하중에 맞춘 쪽은 구멍 난 가는 팔, 흔들리는 하중에 맞춘 쪽은 속이 찬 위쪽 팔을 가짐" src="docs/media/bracket-comparison.png" width="720">
</p>

<p align="center"><sub>왼쪽은 똑바로 매달린 하중에, 오른쪽은 흔들리는 하중(σ = 30°)에 맞춰 최적화했습니다. 시작점 하나의 예입니다.</sub></p>

아래 표는 예상한 방향만 보고 만든 설계와 trabec의 설계를 비교합니다. 가장 불리한 5 % 방향에서 평균 컴플라이언스가 얼마나 달라졌는지이며, 낮을수록 뻣뻣합니다.

| 부품 | 흔들림 σ = 15° | 흔들림 σ = 30° |
|---|---|---|
| 외팔보 | −23 % [−29, −17] | −51 % [−62, −40] |
| 벽 브래킷 | −38 % [−40, −37] | −62 % [−64, −60] |

무작위 시작점 9개에서 FEM을 풀어 구한 값이고, 괄호는 95 % 구간입니다. 격자는 2.5 mm 셀로 24 × 8 × 8개와 24 × 16 × 24개인 작은 문제입니다. σ = 30°의 이득은 [같은 형상을 네 배 촘촘한 격자에서 다시 풀어도 유지됩니다](docs/results/README.md#do-the-numbers-hold-on-a-finer-mesh)(−49 %, −62 %). **이득은 대부분 옆에서 오는 힘을 함께 고려한 데서 나옵니다.** 똑바른 하중과 옆 하중을 하나씩만 넣어도 비슷하게 좋아집니다. 흔들리는 폭까지 정확히 알면 더 나아지는지는 [아직 결론이 나지 않았습니다](docs/results/ablation/README.md#does-knowing-σ-help).

### 갤러리

#### 구조 · 탄성 (Elasticity)

<table>
<tr>
<td width="50%" valign="top"><img alt="천천히 도는 최적화된 드론 프레임. 팔은 초록색에서 빨간색, 모터 자리는 파란색" src="docs/media/stress-turntable.gif" width="100%"><br><sub><b>응력.</b> 최적화한 드론 프레임입니다. 색은 아홉 하중 조건 가운데 가장 큰 폰 미제스 응력이며, 파란색이 0, 빨간색이 6 MPa 이상입니다.</sub></td>
<td width="50%" valign="top"><img alt="첫 번째 진동 모드로 휘는 드론 프레임 두 개. 납작한 쪽은 느리게, 최적화한 쪽은 훨씬 빠르게 움직임" src="docs/media/vibration.gif" width="100%"><br><sub><b>진동.</b> 모터와 적재물을 달고 공중에 떠 있을 때의 1차 고유 진동수입니다. 같은 질량에서 납작한 프레임은 27 Hz, 최적화한 프레임은 73 Hz입니다. <a href="docs/results/README.md#how-much-is-depth">대부분은 높이 덕입니다</a>. 단순한 리브 프레임도 63 Hz까지 올라가지만, 설계 하중에서는 약 두 배 더 휩니다. 21배 느리게, 움직임은 과장해서 보여 줍니다. <a href="docs/results/README.md#natural-frequencies">수치</a></sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="부피 20%의 73,728셀 벽 브래킷(1.25 mm) 두 개를 나란히 돌린 모습: 결정론적 설계(σ = 0°, 슬레이트)와 흔들리는 하중용 강건 설계(σ = 30°, 코발트)" src="docs/media/bracket-pair.gif" width="100%"><br><sub><b>같은 재료, 다른 답.</b> 고해상도 벽 브래킷(1.25 mm 셀 73,728개, 부피 20%)입니다. 왼쪽은 똑바로 매달린 하중(σ = 0°), 오른쪽은 흔들리는 하중(σ = 30°)에 맞췄습니다.</sub></td>
<td width="50%" valign="top"><img alt="73,728셀 벽 브래킷(1.25 mm)을 가로지르는 움직이는 단면도. 주황빛 절단면이 속이 빈 아치와 볼트 구멍, 핀 구멍을 보여 줌" src="docs/media/beam-section.gif" width="100%"><br><sub><b>속.</b> 73,728셀 벽 브래킷(1.25 mm)의 움직이는 단면입니다. 코랄색 단면으로 볼트 구멍과 핀 구멍, 속이 빈 아치 구조를 볼 수 있습니다.</sub></td>
</tr>
</table>

<sub>납작한 프레임: Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded)</sub>

#### 열전도 · 공랭 대류 (Thermal &amp; Convection)

<table>
<tr>
<td width="50%" valign="top"><img alt="공랭 방열판(1.0 mm 셀 55,296개)을 3D로 돌린 정상상태 온도 히트맵. 파란 방사형 핀 끝(1.7 K)에서 붉은 칩 중심(4.6 K)까지의 온도 분포를 표시" src="docs/media/fin-heatmap.gif" width="100%"><br><sub><b>표면 대류 (Robin BC).</b> 55,296셀 공랭 방열판(1.0 mm, 무료 Colab T4에서 242단계 수렴). 고정 T = 0 냉각면 없이, 가정한 일정 대류계수 h_conv = 500 W/(m²·K)로 노출된 고체-공기 경계면에서 열을 방출합니다(CFD 아님). 색은 10 W 기준 외기 대비 온도 상승(ΔT 1.7–4.6 K)입니다.</sub></td>
<td width="50%" valign="top"><img alt="두 개의 고정 T = 0 냉각 막대로 열을 전도하는 방열판(1.0 mm 셀 32,000개)의 정상상태 온도 히트맵. 파란 냉각 막대(0.0 K)에서 따뜻한 바닥 칩 면(5.5 K)까지 표시" src="docs/media/heat-sink-heatmap.gif" width="100%"><br><sub><b>순수 열전도.</b> 32,000셀 방열판(1.0 mm, 무료 Colab T4에서 191단계 수렴)으로, 옆면은 단열이고 상단 두 개의 T = 0 냉각 막대로만 열이 빠집니다. 색은 10 W 기준 냉각 막대 대비 온도 상승(ΔT 0.0–5.5 K)입니다.</sub></td>
</tr>
</table>

## 말로 부품 고치기

```bash
uv run trabec edit problems/scenes/wall_bracket.yaml "볼트 구멍을 5 mm 아래로" --out build/bracket.yaml
```

<p align="center">
  <img alt="볼트 받침 네 개와 공구 공간이 5 mm 아래로 옮겨지기 전과 뒤의 벽 브래킷 장면. 원래 자리는 회색 윤곽으로 남아 있음" src="docs/media/agent-edit.png" width="720">
</p>

<p align="center"><sub>왼쪽은 고치기 전, 오른쪽은 고친 뒤입니다. 회색 윤곽이 볼트 받침의 원래 자리이고, 주황색은 비워 둬야 하는 공간입니다.<br>
아래쪽 받침이 들어가도록 에이전트가 블록 바닥도 5 mm 늘렸습니다.</sub></p>

에이전트는 형상, 볼트 구멍, 고정면, 하중, 물리 종류까지 고칩니다. 확인은 엔진이 맡습니다.

- 무엇이 바뀌었는지 정확히 적고 전후 그림을 그립니다.
- 만들 수 없는 장면은 거절하고, 하중이나 고정면이 부품에서 떨어지면 경고합니다.
- 온도를 추정해 비현실적인 열은 에이전트에게 돌려보냅니다.

**에이전트가 쓴 조건은 사람이 확인해야 계산할 수 있습니다.** `ANTHROPIC_API_KEY`가 있으면 Claude API를, 없으면 Claude Code 명령줄을 씁니다([설정](docs/guide.ko.md#에이전트-쓰기)).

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
| [방열판](problems/heat_sink.yaml) | T = 0 냉각 막대 순수 열전도 | 뜨거운 지점의 위치 |
| [핀 방열판](problems/fin_sink.yaml) | 열전도 + 표면 대류(Robin BC, T = 0 벽 없음) | 뜨거운 지점의 위치 |

**열탄성 연성 (Thermo-elasticity)**

| 예제 | 경계 조건 | 불확실한 것 |
|---|---|---|
| [가열 브래킷](problems/heated_bracket.yaml) | 열변형률 + 자중 | 발열량 |

상자, 원기둥, 구, 닫힌 메시로 나타낼 수 있는 부품은 코드 없이 [장면 파일](problems/scenes/)만 쓰면 됩니다.

## 결과를 믿기 전에

- **개념 검증 단계입니다.** 실물 시험과 맞춰 본 적이 없습니다.
- **하중과 재료값은 대부분 가정**이며 파일마다 `assumed`로 표시했습니다.
- **더 뻣뻣하다고 더 강한 것은 아닙니다.** 목적은 강성입니다. 함께 나오는 응력은 격자 크기와 가정한 하중에 따라 달라지므로 강도 판정이 아닙니다. [드론 프레임](docs/results/README.md#drone-frame-at-equal-mass)에서 같은 무게로 비교한 두 값을 볼 수 있습니다.
- **모든 예제가 통과한 것은 아닙니다.** 다리 상판은 불확실성을 넣은 이득이 있는지 보는 기준에서 떨어졌습니다. [결과](docs/results/README.md)를 보세요.
- **유체, 소성, 접촉, 피로는 풀지 않습니다.** 표면 대류(`fin_sink`)는 노출된 고체-공기 경계면에 가정한 일정 `h_conv`를 쓰는 모델이며 CFD(유동·부력·압력강하·채널 간격)가 아닙니다.

## 문서

| 문서 | 내용 |
|---|---|
| [사용 안내](docs/guide.ko.md) | 스튜디오, 연구용 대시보드, Google Colab, 명령줄, 장면 파일, 에이전트, Modal, 영상 |
| [Colab 노트북](notebooks/trabec_quickstart.ipynb) | Google Colab(T4 GPU·CPU)에서 예제를 돌려 보고 STL/3MF 내려받기 |
| [결과](docs/results/README.md) | 무엇을 어떻게 쟀고 무엇이 실패했는지(영어) |
| [기준 형상](problems/reference/README.md) | 드론 비교 형상의 출처와 라이선스 |

## 기여

이슈나 `develop`으로 보내는 PR을 환영합니다. 먼저 `uv run ruff check .`와 `uv run pytest -n auto -m "not fem and not gpu and not slow"`를 돌려 주세요.

## 라이선스

MIT입니다([LICENSE](LICENSE)). 드론 기준 형상은 CC BY 4.0입니다([출처](problems/reference/README.md)).
