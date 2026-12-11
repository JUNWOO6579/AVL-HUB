#!/usr/bin/env python3
"""키오스크용 '투명 마우스 커서' 테마를 만든다.

cage 는 커서를 숨기는 옵션이 없어서, 터치 패널이 포인터 장치로 잡히면
화면 가운데에 화살표 커서가 계속 보인다. 모든 커서 모양을 1x1 투명 이미지로
바꾼 테마를 만들어 XCURSOR_PATH / XCURSOR_THEME 로 지정하면 커서가 안 보인다.

사용: python3 make_blank_cursor.py /usr/local/share/avl-hub/cursors
  → <폴더>/avl-blank/cursors/*  와  <폴더>/default → avl-blank 링크 생성
"""
import os
import struct
import sys

THEME = "avl-blank"

# X11 이름 + CSS(cursor-shape) 이름. 'default' 파일이 실제 이미지, 나머지는 링크
NAMES = """
left_ptr arrow top_left_arrow pointer hand hand1 hand2 pointing_hand
text xterm ibeam vertical-text crosshair cross tcross cell
wait watch progress left_ptr_watch half-busy busy
grab grabbing openhand closedhand fleur move all-scroll dnd-move dnd-none
not-allowed no-drop crossed_circle forbidden circle copy alias dnd-copy dnd-link
help question_arrow context-menu
col-resize row-resize ew-resize ns-resize nesw-resize nwse-resize
e-resize n-resize s-resize w-resize ne-resize nw-resize se-resize sw-resize
sb_h_double_arrow sb_v_double_arrow h_double_arrow v_double_arrow
size_hor size_ver size_bdiag size_fdiag split_h split_v
top_side bottom_side left_side right_side
top_left_corner top_right_corner bottom_left_corner bottom_right_corner
zoom-in zoom-out
""".split()


def blank_xcursor() -> bytes:
    """크기 24, 1x1 투명 픽셀 하나짜리 Xcursor 파일."""
    nominal = 24
    image_type = 0xFFFD0002
    header = struct.pack("<4sIII", b"Xcur", 16, 0x10000, 1)
    toc_pos = 16 + 12
    toc = struct.pack("<III", image_type, nominal, toc_pos)
    image = struct.pack(
        "<IIIIIIIII", 36, image_type, nominal, 1, 1, 1, 0, 0, 0
    ) + struct.pack("<I", 0x00000000)
    return header + toc + image


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    base = sys.argv[1]
    cursors = os.path.join(base, THEME, "cursors")
    os.makedirs(cursors, exist_ok=True)

    with open(os.path.join(cursors, "default"), "wb") as f:
        f.write(blank_xcursor())
    for name in NAMES:
        path = os.path.join(cursors, name)
        if os.path.lexists(path):
            os.remove(path)
        os.symlink("default", path)

    with open(os.path.join(base, THEME, "index.theme"), "w") as f:
        f.write("[Icon Theme]\nName=AVL blank cursor\n")

    # 예전 cage 는 XCURSOR_THEME 를 무시하고 'default' 테마를 쓰므로 그 이름으로도 연결
    default_link = os.path.join(base, "default")
    if os.path.lexists(default_link):
        os.remove(default_link)
    os.symlink(THEME, default_link)
    print(f"[*] 투명 커서 테마 생성: {os.path.join(base, THEME)}")


if __name__ == "__main__":
    main()
