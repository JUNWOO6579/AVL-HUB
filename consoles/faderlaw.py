"""
UI 페이더 위치(0.0~1.0) <-> dB 변환 공용 함수.

모든 드라이버가 같은 곡선을 쓰게 해서, 어떤 믹서를 붙여도 웹 UI 페이더의
'느낌'(0.75 지점 = 0 dB)이 같도록 맞춘다. 곡선은 Behringer X32 페이더 법칙
(4구간 선형)을 쓴다: 0.0=-inf, 0.0625=-60, 0.25=-30, 0.5=-10, 0.75=0, 1.0=+10 dB.
"""

NEG_INF = float("-inf")


def norm_to_db(pos: float) -> float:
    p = max(0.0, min(1.0, float(pos)))
    if p <= 0.0:
        return NEG_INF
    if p >= 0.5:
        return p * 40.0 - 30.0
    if p >= 0.25:
        return p * 80.0 - 50.0
    if p >= 0.0625:
        return p * 160.0 - 70.0
    return p * 480.0 - 90.0


def db_to_norm(db: float) -> float:
    if db is None or db <= -90.0:
        return 0.0
    if db >= 10.0:
        return 1.0
    if db >= -10.0:
        return (db + 30.0) / 40.0
    if db >= -30.0:
        return (db + 50.0) / 80.0
    if db >= -60.0:
        return (db + 70.0) / 160.0
    return (db + 90.0) / 480.0
