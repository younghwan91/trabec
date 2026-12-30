"""What the editor's form, drafts and previews say, in Korean and in English.

A message is `say(code, **values)`: a `Said`, which is its Korean text (it compares, hashes and
serialises as that string) and keeps its code and values, so `render(message, "en")` can say the
same in English. A value may be a `Said` itself, or a tuple of them, and is rendered too. A
message that went through JSON is a plain `str` and comes back from `render` as it is.

`KO` and `EN` hold the same codes with the same parameters (the test keeps them equal). Korean
particles that depend on the word before them are chosen here.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal


class Said(str):
    """A message: its Korean text, with the `code` and `values` it was made of."""

    code: str
    values: dict

    def __new__(cls, text: str, code: str = "", values: dict | None = None) -> Said:
        said = super().__new__(cls, text)
        said.code, said.values = code, values or {}
        return said


def say(code: str, /, **values) -> Said:
    return Said(KO[code](**values), code, values)


def render(text: str, lang: Literal["en", "ko"]) -> str:
    """`text` in `lang`; a plain `str` (no `Said`) comes back unchanged."""
    if not isinstance(text, Said):
        return text
    table = {"en": EN, "ko": KO}[lang]
    return table[text.code](**{k: _value(v, lang) for k, v in text.values.items()})


def _value(v: object, lang: Literal["en", "ko"]) -> object:
    if isinstance(v, tuple):
        return tuple(_value(x, lang) for x in v)
    return render(v, lang) if isinstance(v, str) else v


def _final(word: str) -> int:
    """The final consonant of the word's last syllable (Hangul), 0 for none."""
    return (ord(word[-1]) - 0xAC00) % 28


def _subject(word: str) -> str:
    return f"{word}{'이' if _final(word) else '가'}"


def _toward(word: str) -> str:
    return f"{word}{'로' if _final(word) in (0, 8) else '으로'}"  # 8: a final ㄹ


def _range_ko(lo: str, hi: str, lo_open: bool, hi_open: bool) -> str:
    return f"{lo} {'초과' if lo_open else '이상'} {hi} {'미만' if hi_open else '이하'}여야 합니다"


def _range_en(lo: str, hi: str, lo_open: bool, hi_open: bool) -> str:
    if not (lo_open or hi_open):
        return f"must be between {lo} and {hi}"
    low = "greater than" if lo_open else "at least"
    return f"must be {low} {lo} and {'less than' if hi_open else 'at most'} {hi}"


def _and(words: tuple[str, ...]) -> str:
    return " and ".join(w for w in (", ".join(words[:-1]), words[-1]) if w)


def _count(n: int, one: str, more: str) -> str:
    return f"{n} {one if n == 1 else more}"


KO: dict[str, Callable[..., str]] = {
    # the studio: confirming a run
    "run_title_too_long": lambda limit: f"실행 이름은 {limit}자까지 적을 수 있습니다",
    "run_title_characters": lambda: "실행 이름에 줄바꿈이나 보이지 않는 문자를 넣을 수 없습니다",
    "confirm_old_revision": lambda: "더 새로운 판이 있습니다. 마지막 판을 확인해 주세요",
    "confirm_unusable": lambda: "이 판의 장면 파일은 확인할 수 없습니다",
    "confirm_needs_preview": lambda h: (
        f"셀 크기 {h} mm에서 통과한 미리보기가 있어야 확인할 수 있습니다"
    ),
    "confirm_not_started": lambda: "조건을 보여 줄 엔진을 시작하지 못했습니다",
    "confirm_timeout": lambda seconds: f"엔진이 조건을 {seconds}초 안에 보여 주지 못했습니다",
    "confirm_engine_failed": lambda exit_code: (
        f"엔진이 조건을 보여 주지 못하고 끝났습니다(종료 코드 {exit_code})"
    ),
    "confirm_digest_differs": lambda: "엔진이 읽은 조건이 이 판의 조건과 다릅니다",
    "confirm_expired": lambda: "확인 시간이 지났거나 이미 쓴 확인입니다. 조건을 다시 확인해 주세요",
    "confirm_changed": lambda: "이 창을 연 뒤 조건이 바뀌었습니다. 조건을 다시 확인해 주세요",
    "confirm_copy_failed": lambda: "실행할 장면의 사본을 쓰지 못했습니다",
    # names
    "elasticity": lambda: "탄성",
    "conduction": lambda: "열전도",
    "thermoelastic": lambda: "열-탄성",
    "role_design": lambda: "설계",
    "role_keep_solid": lambda: "고체",
    "role_keep_out": lambda: "비움",
    "role_void": lambda: "설계 밖",
    "load": lambda: "하중",
    "support": lambda: "지지",
    "mass": lambda: "질량",
    "volume_fraction": lambda: "부피 분율",
    "force": lambda: "힘",
    "heat_source": lambda: "열원",
    # values
    "none": lambda: "없음",
    "grid_face": lambda face: f"격자 면 {face}",
    "list": lambda items: " ".join(items),
    "change": lambda was, now: f"{was} → {now}",
    # a field of the wrong kind
    "not_an_object": lambda: "객체여야 합니다",
    "not_a_list": lambda: "목록이어야 합니다",
    "not_a_number": lambda: "숫자여야 합니다",
    "not_finite": lambda: "유한한 숫자여야 합니다",
    "not_an_integer": lambda: "정수여야 합니다",
    "not_a_boolean": lambda: "true 또는 false여야 합니다",
    "out_of_range": _range_ko,
    "unknown_field": lambda: "모르는 칸입니다",
    "missing_field": lambda: "빠졌습니다",
    # a form's refusals
    "bad_physics": lambda: "물리는 탄성, 열전도, 열-탄성 가운데 하나여야 합니다",
    "unknown_region": lambda: "모르는 영역입니다",
    "unknown_region_named": lambda name: f"모르는 영역입니다: {name}",
    "load_named_as_delta_t": lambda: "균일 온도 차와 이름이 같습니다",
    "load_named_as_couple": lambda: "출발점의 짝힘과 이름이 같습니다",
    "bad_load_name": lambda: (
        "새 하중의 이름은 영문자로 시작하는 40자 이하의 영문·숫자·밑줄이어야 합니다"
    ),
    "force_or_heat": lambda: "힘과 열원 가운데 하나만 있어야 합니다",
    "bad_plane": lambda: "흔들림 평면은 xy, yz, xz 가운데 하나여야 합니다",
    "heat_has_no_direction": lambda: "열원에는 방향 불확실성을 둘 수 없습니다",
    "no_delta_t_in_start": lambda: "출발점에 균일 온도 차가 없어 값을 줄 수 없습니다",
    "zero_delta_t": lambda: "0은 쓸 수 없습니다. 없애려면 비워 두세요",
    "no_supports": lambda: "지지가 하나도 없습니다",
    "bad_fix": lambda: "고정 축은 x, y, z 가운데 겹치지 않게 골라야 합니다",
    "nodes_only_region": lambda: "절점만 있는 영역이라 역할을 줄 수 없습니다",
    "bad_role": lambda: "역할은 설계, 고체, 비움, 설계 밖 가운데 하나여야 합니다",
    "void_not_allowed": lambda: (
        "이 출발점은 형상 전체가 설계 영역이라 [설계 밖]을 고를 수 없습니다"
    ),
    "missing_role": lambda: "역할이 빠졌습니다",
    "other_constraint": lambda what: f"출발점이 쓰는 {what}만 바꿀 수 있습니다",
    "face_defined_otherwise": lambda name, face: (
        f"출발점의 {name} 영역은 격자 면({face})과 정의가 달라 고를 수 없습니다"
    ),
    "load_not_in_physics": lambda physics, what: f"{physics}에는 {what}을 둘 수 없습니다",
    "fix_not_in_physics": lambda physics: f"{physics}에는 고정 축을 둘 수 없습니다",
    "cooled_not_in_physics": lambda physics: f"{physics}에는 냉각 지지를 둘 수 없습니다",
    "no_load_left": lambda: "하중이 하나도 남지 않습니다",
    "no_support_left": lambda: "지지가 하나도 남지 않습니다",
    "no_case_left": lambda: "하중 경우가 하나도 남지 않습니다",
    "support_locked": lambda: "이 지지는 여기서 바꾸거나 지울 수 없습니다",
    "cooled_needs_temperature": lambda: "냉각하는 지지가 있으면 냉각면 온도를 적어야 합니다",
    "empty_support": lambda: "고정 축이나 냉각 중 하나는 있어야 합니다",
    "carrying_region_kept": lambda kinds: (
        f"{_subject('·'.join(kinds))} 걸린 영역은 비울 수 없습니다"
    ),
    "swing_needs_sigma": lambda: "흔들리는 하중이 있으면 방향 σ를 적어야 합니다",
    "physics_locked": lambda: (
        "이 출발점에는 지금 물리에서만 쓸 수 있는 조건이 있어 물리를 바꿀 수 없습니다"
    ),
    "material_lacks": lambda key, physics: (
        f"출발점의 재료에 {key} 값이 없어 {_toward(physics)} 바꿀 수 없습니다"
    ),
    # run settings
    "bad_h": lambda choices: f"h는 {', '.join(choices)} mm 중 하나여야 합니다",
    "too_many_cells": lambda h, cells, limit: (
        f"h {h} mm에서는 셀이 {cells:,}개로 상한 {limit:,}개를 넘습니다"
    ),
    # conditions the form cannot edit
    "fixed_three_points": lambda region: f"{region} 세 점 고정",
    "fixed_all_nodes": lambda region: f"{region} 모든 절점 고정",
    "couple": lambda name, moment, axis, parts: (
        f"{name}: 짝힘 {moment} N·mm, {axis}축, 부분 {parts}개"
    ),
    "free_body": lambda masses, total: f"자유 물체: 질량 {masses}곳, 모두 {total} g",
    # changes
    "physics_changed": lambda was, now: f"{was} → {now} (단위도 맞췄습니다)",
    "face_region_added": lambda: "격자 면 영역을 추가했습니다",
    "made_solid": lambda: "하중이나 지지가 걸려 고체로 바꿨습니다",
    "support_unused": lambda physics: f"{physics}에서 쓰지 않는 지지라 뺐습니다",
    "load_unused": lambda physics: f"{physics}에서 쓰지 않는 하중이라 뺐습니다",
    "value_unused": lambda physics: f"{physics}에서 쓰지 않아 뺐습니다",
    "deleted": lambda: "지웠습니다",
    "added": lambda: "추가했습니다",
    "swing_off": lambda: "방향 불확실성을 껐습니다",
    "case_without_loads": lambda: "남은 하중이 없어 지웠습니다",
    "factors_dropped": lambda: "빠진 하중의 계수를 뺐습니다",
    # drafts
    "unknown_template": lambda: "출발점 목록에 없는 이름입니다",
    "unusable_template": lambda: "편집기에서 쓸 수 있는 출발점이 아닙니다",
    "too_many_revisions": lambda limit: f"초안의 판은 {limit}개까지입니다",
    # previews
    "preview_label": lambda: "조건 미리보기 — 계산 전",
    "engine_refused": lambda: "엔진이 이 조건을 받아들이지 않았습니다.",
    "preview_timeout": lambda seconds: f"미리보기가 {seconds}초 안에 끝나지 않았습니다",
    "preview_not_started": lambda: "미리보기 명령을 시작하지 못했습니다",
    "preview_bad_answer": lambda exit_code: (
        f"미리보기가 알 수 없는 답으로 끝났습니다(종료 코드 {exit_code})"
    ),
    "preview_exit_code": lambda exit_code: f"미리보기가 종료 코드({exit_code})로 끝났습니다",
    "scene_unreadable": lambda: "장면 파일을 읽지 못했습니다",
    # the studio: opened files and run settings
    "file_too_big": lambda kb: f"파일이 너무 큽니다. {kb} KiB까지 열 수 있습니다",
    "file_not_utf8": lambda: "UTF-8로 저장한 파일이 아닙니다",
    "file_not_yaml": lambda: "YAML 문서 하나로 읽을 수 없는 파일입니다",
    "file_has_alias": lambda: "YAML 별칭(*이름)을 쓴 파일은 열 수 없습니다",
    "file_too_deep": lambda limit: f"목록과 객체가 {limit}단계보다 깊게 겹친 파일은 열 수 없습니다",
    "file_too_many_items": lambda limit: (
        f"값, 목록, 객체가 모두 {limit:,}개를 넘는 파일은 열 수 없습니다"
    ),
    "not_a_scene": lambda: "trabec.scene/1 장면 파일이 아닙니다",
    "mesh_scene": lambda: "메시 파일을 쓰는 장면은 스튜디오에서 열 수 없습니다",
    "scene_not_shown": lambda: "이 장면은 스튜디오의 입력 화면에 담을 수 없습니다",
    "bad_file_h": lambda: "파일의 geometry.h_mm에 0보다 큰 셀 크기를 숫자로 적어야 합니다",
    "file_grid_uncountable": lambda: (
        "파일의 크기와 셀 크기(geometry.h_mm)로는 셀을 셀 수 없습니다. 값을 확인해 주세요"
    ),
    "bad_studio_h": lambda own, choices: (
        f"셀 크기는 {own} mm 이하, {own} mm의 배수, {', '.join(choices)} mm 가운데 하나여야 합니다"
    ),
    "too_many_cells_fits": lambda h, cells, limit, fits: (
        f"h {h} mm에서는 셀이 {cells:,}개로 상한 {limit:,}개를 넘습니다. "
        f"{fits} mm로 하면 들어갑니다"
    ),
    # the studio: a part of the reader's own
    "modes_need_forces": lambda: "힘을 받는 부품만 진동을 계산할 수 있습니다",
    "modes_need_a_result": lambda: "끝까지 계산된 결과만 진동을 계산할 수 있습니다",
    "modes_too_slow": lambda seconds: f"진동 계산이 {seconds}초 안에 끝나지 않았습니다",
    "modes_failed": lambda reason: f"진동을 계산하지 못했습니다. {reason}".strip(),
    "device_gone": lambda: (
        "이 실행이 쓰던 GPU를 찾지 못했습니다. 스튜디오를 닫고 터미널에서 "
        "‘uv run --no-sync trabec studio’를 실행한 뒤 이어서 해 주세요"
    ),
    "update_no_answer": lambda: "GitHub에서 답을 받지 못했습니다. 인터넷 연결을 확인해 주세요",
    "update_no_git": lambda: "git으로 받은 저장소가 아니어서 스튜디오가 업데이트할 수 없습니다",
    "update_other_branch": lambda: "main 브랜치가 아니어서 스튜디오가 업데이트하지 않습니다",
    "update_changed_files": lambda: "직접 고친 파일이 있어 스튜디오가 업데이트하지 않습니다",
    "update_own_commits": lambda: (
        "main 브랜치에 직접 만든 커밋이 있어 스튜디오가 업데이트하지 않습니다"
    ),
    "update_file_in_the_way": lambda path: (
        f"새 버전에 들어 있는 파일 자리에 이미 다른 파일이 있습니다: {path}. "
        "그 파일을 옮긴 뒤 다시 해 보세요"
    ),
    "update_not_put_back": lambda: (
        "업데이트가 도중에 멈췄고 원래 버전으로 다 되돌리지 못했습니다. "
        "저장소 폴더에서 git status로 확인해 주세요"
    ),
    "update_no_uv": lambda: "uv를 찾지 못해 스튜디오가 업데이트할 수 없습니다",
    "update_not_newer": lambda: "지금 버전보다 새로운 버전이 아닙니다",
    "update_under_way": lambda: "업데이트하는 중입니다. 스튜디오가 다시 켜질 때까지 기다려 주세요",
    "update_while_running": lambda: (
        "계산 중이거나 기다리는 것이 있습니다. 끝난 뒤에 업데이트하세요"
    ),  # noqa: E501
    "update_failed": lambda: "업데이트하지 못했습니다. 지금 버전을 그대로 씁니다",
    "update_sync_failed": lambda: "필요한 패키지를 설치하지 못해 원래 버전으로 되돌렸습니다",
    "print_file_failed": lambda: "3MF 파일을 만들지 못했습니다. STL 파일을 내려받아 쓰세요",
    "unknown_slicer": lambda: "이 컴퓨터에서 찾지 못한 슬라이서입니다",
    "slicer_not_started": lambda name: f"{name} 프로그램을 시작하지 못했습니다",
    "modes_busy": lambda: "다른 진동을 계산하고 있습니다. 끝난 뒤에 다시 눌러 주세요",
    "unknown_device": lambda: "이 컴퓨터에서 쓸 수 없는 계산 장치입니다",
    "not_three_numbers": lambda: "x, y, z 세 숫자가 있어야 합니다",
    "too_many": lambda limit: f"{limit}개까지 만들 수 있습니다",
    "bad_area_name": lambda: "직접 만든 위치의 이름은 area1, area2처럼 적어야 합니다",
    "bad_face": lambda: "면은 -x, +x, -y, +y, -z, +z 가운데 하나여야 합니다",
    "face_needs_box": lambda: "바깥 면의 일부는 상자 모양 부품에서만 고를 수 있습니다",
    "empty_box": lambda: "끝나는 값이 시작하는 값보다 커야 합니다",
    "area_outside": lambda: "부품 밖에 있는 위치입니다. 범위를 고치거나 다시 표시해 주세요",
    "part_too_thin": lambda limit: (
        f"크기에 비해 너무 얇아 셀 {limit:,}개로 나눌 수 없습니다. "
        "더 두껍거나 작은 부품이어야 합니다"
    ),
    "region_name_taken": lambda: "부품에 이미 있는 영역의 이름입니다",
    "area_moved": lambda: "위치를 바꿨습니다",
    "bad_case_name": lambda: (
        "하중 조건의 이름은 영문자로 시작하는 40자 이하의 영문·숫자·밑줄이어야 합니다"
    ),
    "case_name_taken": lambda: "여기서 바꿀 수 없는 하중 조건의 이름입니다",
    "unknown_load": lambda: "모르는 하중입니다",
    "case_without_a_load": lambda: "0이 아닌 하중이 하나는 있어야 합니다",
    "case_changed": lambda: "하중 조건을 바꿨습니다",
    "size_is_fixed": lambda: "이 부품의 크기는 여기서 바꿀 수 없습니다",
    "scale_needs_stl": lambda: "배율은 STL 파일로 연 부품에서만 바꿀 수 있습니다",
    "stl_unreadable": lambda: "STL 파일로 읽을 수 없습니다",
    "stl_flat": lambda: "두께가 없는 형상이라 부품으로 쓸 수 없습니다",
    "stl_too_fine": lambda triangles, limit: (
        f"삼각형이 {triangles:,}개로 상한 {limit:,}개를 넘습니다. 더 성기게 내보내 주세요"
    ),
    # the studio: the server
    "wrong_host": lambda address: f"이 주소로는 스튜디오를 열 수 없습니다. {address} 주소로 여세요",
    "wrong_origin": lambda: "스튜디오의 화면에서 보낸 요청만 받습니다",
    "not_json_type": lambda: "요청 형식은 application/json이어야 합니다",
    "body_too_big": lambda kb: f"요청이 너무 큽니다. {kb} KiB까지 받습니다",
    "body_not_json": lambda: "요청 본문이 올바른 JSON 객체가 아닙니다",
    "server_failed": lambda: "스튜디오 안에서 오류가 났습니다. 자세한 내용은 터미널에 있습니다",
    "no_such_address": lambda: "스튜디오에 없는 주소입니다",
    "wrong_method": lambda: "이 주소에서는 쓸 수 없는 방식의 요청입니다",
    "not_text": lambda: "글이어야 합니다",
    "draft_not_found": lambda: "초안이나 판을 찾지 못했습니다",
    "draft_moved": lambda latest: f"초안이 그사이 바뀌었습니다. 최신 판 {latest}에서 고쳐 주세요",
    "run_not_found": lambda: "실행을 찾지 못했습니다",
    "run_cannot_resume": lambda: (
        "수렴하지 않고 끝난 실행이나 이어서 하다가 멈춘 실행만 이어서 할 수 있습니다"
    ),
    "run_cannot_requeue": lambda: "멈춰 있거나 중단된 실행만 다시 시작할 수 있습니다",
    "run_scene_unusable": lambda: "이 실행의 조건 파일을 읽을 수 없어 새 초안을 만들지 못했습니다",
    "live_not_found": lambda: "실행 중인 형상의 기록을 찾지 못했습니다",
    "file_not_found": lambda: "파일을 찾지 못했습니다",
    "stl_too_big": lambda mb: f"STL 파일이 {mb} MiB를 넘어 보낼 수 없습니다",
    "stl_not_a_result": lambda: "끝까지 계산되고 검사를 통과한 결과만 파일로 받을 수 있습니다",
    "scene_view_unusable": lambda: "조건을 그릴 파일(scene.json)을 읽을 수 없습니다",
    # the studio: filling conditions from a plain-language request
    "ask_empty": lambda: "바꾸고 싶은 내용을 적어 주세요",
    "ask_too_long": lambda limit: f"요청은 {limit}자까지 적을 수 있습니다",
    "ask_no_runner": lambda: "이 컴퓨터에서 사용할 수 있는 Claude API 키나 Claude Code가 없습니다",
    "ask_bad_runner": lambda: "TRABEC_AGENT_RUNNER 값이 올바르지 않습니다(api 또는 claude-code)",
    "ask_no_sdk": lambda: (
        "Claude API를 쓰려면 anthropic 패키지가 필요합니다(uv sync --extra agent)"
    ),
    "ask_bad_key": lambda: "Claude API 키가 거부되었습니다. ANTHROPIC_API_KEY를 확인해 주세요",
    "ask_rate_limit": lambda: "Claude API 호출 한도에 도달했습니다. 잠시 뒤 다시 해 주세요",
    "ask_timeout": lambda seconds: f"응답이 {seconds}초 안에 오지 않았습니다",
    "ask_runner_failed": lambda: "응답을 받아오지 못했습니다. 다시 시도해 주세요",
    "ask_failed": lambda: "조건에 맞는 답을 만들지 못했습니다. 더 구체적으로 적어 주세요",
}

EN: dict[str, Callable[..., str]] = {
    # the studio: confirming a run
    "run_title_too_long": lambda limit: f"The name of the run can have at most {limit} characters",
    "run_title_characters": lambda: (
        "The name of the run cannot hold line breaks or invisible characters"
    ),
    "confirm_old_revision": lambda: "There is a newer revision. Confirm the latest one",
    "confirm_unusable": lambda: "The scene file of this revision cannot be confirmed",
    "confirm_needs_preview": lambda h: (
        f"Confirming needs a preview that passed at a cell size of {h} mm"
    ),
    "confirm_not_started": lambda: "The engine that shows the conditions could not be started",
    "confirm_timeout": lambda seconds: (
        f"The engine did not show the conditions within {seconds} seconds"
    ),
    "confirm_engine_failed": lambda exit_code: (
        f"The engine ended without showing the conditions (exit code {exit_code})"
    ),
    "confirm_digest_differs": lambda: (
        "The conditions the engine read are not those of this revision"
    ),
    "confirm_expired": lambda: (
        "This confirmation has expired or was already used. Read the conditions again"
    ),
    "confirm_changed": lambda: (
        "The conditions changed since you opened this window. Read them again"
    ),
    "confirm_copy_failed": lambda: "The copy of the scene for the run could not be written",
    # names
    "elasticity": lambda: "elasticity",
    "conduction": lambda: "heat conduction",
    "thermoelastic": lambda: "thermoelasticity",
    "role_design": lambda: "design",
    "role_keep_solid": lambda: "solid",
    "role_keep_out": lambda: "empty",
    "role_void": lambda: "outside the design",
    "load": lambda: "load",
    "support": lambda: "support",
    "mass": lambda: "mass",
    "volume_fraction": lambda: "volume fraction",
    "force": lambda: "force",
    "heat_source": lambda: "heat source",
    # values
    "none": lambda: "none",
    "grid_face": lambda face: f"grid face {face}",
    "list": lambda items: " ".join(items),
    "change": lambda was, now: f"{was} → {now}",
    # a field of the wrong kind
    "not_an_object": lambda: "must be an object",
    "not_a_list": lambda: "must be a list",
    "not_a_number": lambda: "must be a number",
    "not_finite": lambda: "must be a finite number",
    "not_an_integer": lambda: "must be a whole number",
    "not_a_boolean": lambda: "must be true or false",
    "out_of_range": _range_en,
    "unknown_field": lambda: "unknown field",
    "missing_field": lambda: "missing",
    # a form's refusals
    "bad_physics": lambda: "the physics must be elasticity, heat conduction or thermoelasticity",
    "unknown_region": lambda: "unknown region",
    "unknown_region_named": lambda name: f"unknown region: {name}",
    "load_named_as_delta_t": lambda: "has the same name as the uniform temperature difference",
    "load_named_as_couple": lambda: "has the same name as a couple in the starting problem",
    "bad_load_name": lambda: (
        "the name of a new load must start with an English letter and have at most 40 English "
        "letters, digits and underscores"
    ),
    "force_or_heat": lambda: "must have either a force or a heat source, not both",
    "bad_plane": lambda: "the swing plane must be xy, yz or xz",
    "heat_has_no_direction": lambda: "a heat source cannot have an uncertain direction",
    "no_delta_t_in_start": lambda: (
        "cannot be set: the starting problem has no uniform temperature difference"
    ),
    "zero_delta_t": lambda: "cannot be 0; leave it empty to remove it",
    "no_supports": lambda: "there is no support",
    "bad_fix": lambda: "the fixed axes must be x, y or z, each at most once",
    "nodes_only_region": lambda: "this region has only nodes, so it cannot have a role",
    "bad_role": lambda: "the role must be design, solid, empty or outside the design",
    "void_not_allowed": lambda: (
        "the whole shape is the design region in this starting problem, so [outside the design] "
        "cannot be chosen"
    ),
    "missing_role": lambda: "the role is missing",
    "other_constraint": lambda what: (
        f"only the {what}, which the starting problem uses, can be changed"
    ),
    "face_defined_otherwise": lambda name, face: (
        f"cannot be chosen: the starting problem defines its region {name} differently from the "
        f"grid face ({face})"
    ),
    "load_not_in_physics": lambda physics, what: f"a {what} cannot be used in {physics}",
    "fix_not_in_physics": lambda physics: f"fixed axes cannot be used in {physics}",
    "cooled_not_in_physics": lambda physics: f"a cooled support cannot be used in {physics}",
    "no_load_left": lambda: "no load would be left",
    "no_support_left": lambda: "no support would be left",
    "no_case_left": lambda: "no load case would be left",
    "support_locked": lambda: "this support cannot be changed or deleted here",
    "cooled_needs_temperature": lambda: "a cooled support needs a cooled-face temperature",
    "empty_support": lambda: "must have a fixed axis or be cooled",
    "carrying_region_kept": lambda kinds: (
        f"a region that carries {_and(tuple(f'a {k}' for k in kinds))} cannot be left empty"
    ),
    "swing_needs_sigma": lambda: "a load with an uncertain direction needs a direction σ",
    "physics_locked": lambda: (
        "the physics cannot be changed: the starting problem has conditions that only work with "
        "the current one"
    ),
    "material_lacks": lambda key, physics: (
        f"cannot change to {physics}: the starting problem's material has no {key} value"
    ),
    # run settings
    "bad_h": lambda choices: f"h must be one of {', '.join(choices)} mm",
    "too_many_cells": lambda h, cells, limit: (
        f"h {h} mm gives {cells:,} cells, more than the limit of {limit:,}"
    ),
    # conditions the form cannot edit
    "fixed_three_points": lambda region: f"{region} fixed at three points",
    "fixed_all_nodes": lambda region: f"{region} fixed at all nodes",
    "couple": lambda name, moment, axis, parts: (
        f"{name}: couple of {moment} N·mm about the {axis} axis, {_count(parts, 'part', 'parts')}"
    ),
    "free_body": lambda masses, total: (
        f"free body: {_count(masses, 'mass', 'masses')}, {total} g in total"
    ),
    # changes
    "physics_changed": lambda was, now: f"{was} → {now} (units changed to match)",
    "face_region_added": lambda: "grid face added as a region",
    "made_solid": lambda: "made solid because a load or support sits on it",
    "support_unused": lambda physics: f"support removed: not used in {physics}",
    "load_unused": lambda physics: f"load removed: not used in {physics}",
    "value_unused": lambda physics: f"removed: not used in {physics}",
    "deleted": lambda: "deleted",
    "added": lambda: "added",
    "swing_off": lambda: "direction uncertainty turned off",
    "case_without_loads": lambda: "deleted: it has no loads left",
    "factors_dropped": lambda: "factors of the removed loads taken out",
    # drafts
    "unknown_template": lambda: "not in the list of starting problems",
    "unusable_template": lambda: "this starting problem cannot be used in the editor",
    "too_many_revisions": lambda limit: f"a draft can have at most {limit} revisions",
    # previews
    "preview_label": lambda: "Preview of the conditions — not computed yet",
    "engine_refused": lambda: "The engine did not accept these conditions.",
    "preview_timeout": lambda seconds: f"The preview did not finish within {seconds} seconds",
    "preview_not_started": lambda: "The preview command could not be started",
    "preview_bad_answer": lambda exit_code: (
        f"The preview ended with an answer that could not be read (exit code {exit_code})"
    ),
    "preview_exit_code": lambda exit_code: f"The preview ended with exit code {exit_code}",
    "scene_unreadable": lambda: "The scene file could not be read",
    # the studio: opened files and run settings
    "file_too_big": lambda kb: f"the file is too big; at most {kb} KiB can be opened",
    "file_not_utf8": lambda: "the file is not saved as UTF-8",
    "file_not_yaml": lambda: "the file cannot be read as one YAML document",
    "file_has_alias": lambda: "a file that uses YAML aliases (*name) cannot be opened",
    "file_too_deep": lambda limit: (
        f"a file with lists and objects nested more than {limit} deep cannot be opened"
    ),
    "file_too_many_items": lambda limit: (
        f"a file with more than {limit:,} values, lists and objects cannot be opened"
    ),
    "not_a_scene": lambda: "the file is not a trabec.scene/1 scene",
    "mesh_scene": lambda: "a scene that uses a mesh file cannot be opened in the studio",
    "scene_not_shown": lambda: "the studio's form cannot show this scene",
    "bad_file_h": lambda: "the file's geometry.h_mm must be a cell size: a number greater than 0",
    "file_grid_uncountable": lambda: (
        "the cells of this file cannot be counted; check its dimensions and geometry.h_mm"
    ),
    "bad_studio_h": lambda own, choices: (
        f"the cell size must be {own} mm or finer, a multiple of {own} mm, "
        f"or one of {', '.join(choices)} mm"
    ),
    "too_many_cells_fits": lambda h, cells, limit, fits: (
        f"h {h} mm gives {cells:,} cells, more than the limit of {limit:,}; {fits} mm fits"
    ),
    # the studio: a part of the reader's own
    "modes_need_forces": lambda: "Only a part that carries forces has vibrations to compute",
    "modes_need_a_result": lambda: "Only the result of a finished run can be asked how it vibrates",
    "modes_too_slow": lambda seconds: f"The vibrations were not computed within {seconds} seconds",
    "modes_failed": lambda reason: f"The vibrations could not be computed. {reason}".strip(),
    "device_gone": lambda: (
        "The GPU of this run was not found. Close the studio, start it with "
        "uv run --no-sync trabec studio, and go on from there"
    ),
    "update_no_answer": lambda: "GitHub did not answer. Check the internet connection",
    "update_no_git": lambda: "This copy was not made with git, so the studio cannot update it",
    "update_other_branch": lambda: "This copy is not on the main branch, so the studio leaves it",
    "update_changed_files": lambda: "Files of this copy were changed, so the studio leaves it",
    "update_own_commits": lambda: (
        "The main branch holds commits of your own, so the studio leaves this copy"
    ),
    "update_file_in_the_way": lambda path: (
        f"The new version brings a file where you have one: {path}. Move yours and try again"
    ),
    "update_not_put_back": lambda: (
        "The update stopped halfway and your version could not be put back completely. "
        "Look at git status in the folder of the repository"
    ),
    "update_no_uv": lambda: "uv was not found, so the studio cannot update itself",
    "update_not_newer": lambda: "This is not a newer version than the one you have",
    "update_under_way": lambda: "An update is under way. Wait until the studio is back",
    "update_while_running": lambda: (
        "Something is still being computed or waits. Update once it is done"
    ),
    "update_failed": lambda: "The update did not work. You keep the version you have",
    "update_sync_failed": lambda: (
        "The packages it needs could not be installed. Your version was put back"
    ),
    "print_file_failed": lambda: "The 3MF file could not be made. Download the STL instead",
    "unknown_slicer": lambda: "This slicer was not found on this computer",
    "slicer_not_started": lambda name: f"{name} could not be started",
    "modes_busy": lambda: "Another vibration is being computed. Try again once it is done",
    "unknown_device": lambda: "this computer cannot compute on that device",
    "not_three_numbers": lambda: "must be three numbers, x, y and z",
    "too_many": lambda limit: f"there can be at most {limit}",
    "bad_area_name": lambda: "a place of your own must be named like area1, area2",
    "bad_face": lambda: "the face must be -x, +x, -y, +y, -z or +z",
    "face_needs_box": lambda: "a patch of an outer face can only be chosen on a box",
    "empty_box": lambda: "the end must be larger than the beginning",
    "area_outside": lambda: "lies outside the part; change its range or mark it again",
    "part_too_thin": lambda limit: (
        f"The part is too thin for its size to be divided into {limit:,} cells. It has to be "
        "thicker or smaller"
    ),
    "region_name_taken": lambda: "the part already has a region of this name",
    "area_moved": lambda: "moved",
    "bad_case_name": lambda: (
        "the name of a load case must start with an English letter and have at most 40 English "
        "letters, digits and underscores"
    ),
    "case_name_taken": lambda: "this is the name of a load case that cannot be changed here",
    "unknown_load": lambda: "unknown load",
    "case_without_a_load": lambda: "needs at least one load that is not 0",
    "case_changed": lambda: "changed",
    "size_is_fixed": lambda: "the size of this part cannot be changed here",
    "scale_needs_stl": lambda: "only a part opened as an STL file has a scale",
    "stl_unreadable": lambda: "This file cannot be read as an STL",
    "stl_flat": lambda: "This shape has no thickness, so it cannot be a part",
    "stl_too_fine": lambda triangles, limit: (
        f"It has {triangles:,} triangles, more than the limit of {limit:,}. Export it coarser"
    ),
    # the studio: the server
    "wrong_host": lambda address: f"The studio cannot be opened at this address. Open {address}",
    "wrong_origin": lambda: "Only requests from the studio's own page are accepted",
    "not_json_type": lambda: "The request must be application/json",
    "body_too_big": lambda kb: f"The request is too big; at most {kb} KiB are accepted",
    "body_not_json": lambda: "The request body is not a valid JSON object",
    "server_failed": lambda: "Something went wrong inside the studio. The terminal has the details",
    "no_such_address": lambda: "The studio has no such address",
    "wrong_method": lambda: "This address does not take this kind of request",
    "not_text": lambda: "must be text",
    "draft_not_found": lambda: "The draft or its revision was not found",
    "draft_moved": lambda latest: (
        f"The draft has changed meanwhile. Make the change on the latest revision, {latest}"
    ),
    "run_not_found": lambda: "The run was not found",
    "run_cannot_resume": lambda: (
        "Only a run that ended without converging, or one that was stopped while it was being "
        "continued, can continue"
    ),
    "run_cannot_requeue": lambda: "Only a waiting or interrupted run can be started again",
    "run_scene_unusable": lambda: (
        "No draft could be made: the file with this run's conditions cannot be used"
    ),
    "live_not_found": lambda: "No live shape of this run was found",
    "file_not_found": lambda: "The file was not found",
    "stl_too_big": lambda mb: f"The STL file is over {mb} MiB and cannot be sent",
    "stl_not_a_result": lambda: (
        "Only the result of a run that converged and passed its check can be downloaded"
    ),
    "scene_view_unusable": lambda: "The view of the conditions (scene.json) cannot be read",
    # the studio: filling conditions from a plain-language request
    "ask_empty": lambda: "Write what you want to change",
    "ask_too_long": lambda limit: f"The request can have at most {limit} characters",
    "ask_no_runner": lambda: "No Claude API key or Claude Code is available on this computer",
    "ask_bad_runner": lambda: "TRABEC_AGENT_RUNNER must be api or claude-code",
    "ask_no_sdk": lambda: "The Claude API needs the anthropic package (uv sync --extra agent)",
    "ask_bad_key": lambda: "The Claude API key was refused; check ANTHROPIC_API_KEY",
    "ask_rate_limit": lambda: "The Claude API rate limit was reached; try again later",
    "ask_timeout": lambda seconds: f"No answer came within {seconds} s",
    "ask_runner_failed": lambda: "Could not get an answer. Try again",
    "ask_failed": lambda: "Could not turn that into valid conditions. Try being more specific",
}
