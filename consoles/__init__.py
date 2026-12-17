"""
콘솔 드라이버 레지스트리.

키는 웹 UI(app.js CONSOLE_MODELS)의 id 와 같다. 새 기종은
  1) 드라이버 클래스 작성 (base.UDPConsoleDriver / TCPConsoleDriver 상속)
  2) 아래 CONSOLE_REGISTRY 에 한 줄 추가
  3) app.js CONSOLE_MODELS 에 한 줄 추가
로 끝난다.
"""
from functools import partial

from .allenheath import AHAvantisDriver, AHCQDriver, AHdLiveDriver, AHQuDriver, AHSQDriver
from .behringer_wing import WingDriver
from .behringer_x32 import X32Driver, XAirDriver, XR18Driver
from .generic import GenericOSCDriver, UnsupportedConsole
from .soundcraft_ui import SoundcraftUiDriver
from .yamaha_rcp import YamahaCLQL, YamahaDM3, YamahaDM7, YamahaRivage, YamahaTF


def _todo(reason):
    return partial(UnsupportedConsole, reason=reason)


CONSOLE_REGISTRY = {
    # Behringer / Midas (OSC)
    "WING": WingDriver,
    "X32": X32Driver,
    "M32": X32Driver,
    "XR18": XAirDriver,
    "XAIR": XAirDriver,
    "MR18": XAirDriver,
    # Yamaha (RCP, TCP 49280)
    "DM3": YamahaDM3,
    "DM7": YamahaDM7,
    "TF": YamahaTF,
    "CL_QL": YamahaCLQL,
    "Rivage": YamahaRivage,
    # Allen & Heath (MIDI over TCP 51325)
    "dLive": AHdLiveDriver,
    "Avantis": AHAvantisDriver,
    "SQ": AHSQDriver,
    "Qu": AHQuDriver,
    "CQ": AHCQDriver,
    # Soundcraft
    "Ui": SoundcraftUiDriver,
    "Si": _todo("Soundcraft Si 는 HiQnet(바이너리, TCP 3804) 드라이버가 필요합니다. 로드맵 3단계."),
    "Vi": _todo("Soundcraft Vi 는 HiQnet 드라이버가 필요합니다. 로드맵 3단계."),
    # Midas 대형 콘솔
    "HD96": _todo("Midas HD96 은 공개 네트워크 제어 프로토콜을 찾지 못했습니다. MIDI 연동으로 대체 검토."),
    "PRO": _todo("Midas PRO 시리즈는 MIDI 만 지원합니다. USB-MIDI 드라이버로 대체 검토."),
    # DiGiCo: 사용자 정의 Generic OSC 를 콘솔에서 설정한 뒤 GENERIC_OSC 로 연결
    "Quantum": _todo("DiGiCo 는 콘솔의 Generic OSC 를 설정한 뒤 'GENERIC_OSC' 모델로 연결하세요."),
    "SD": _todo("DiGiCo 는 콘솔의 Generic OSC 를 설정한 뒤 'GENERIC_OSC' 모델로 연결하세요."),
    # PreSonus
    "StudioLive": _todo("PreSonus StudioLive III 는 UCNET(비공개, 역분석 자료만 존재) 드라이버가 필요합니다."),
    # 범용
    "GENERIC_OSC": GenericOSCDriver,
}


# 실기(실제 콘솔)에서 동작을 확인한 기종. 나머지는 가짜 콘솔 시험으로 프로토콜만 확인한 상태
VERIFIED_CONSOLES = {"WING"}


def create_console_driver(console_type: str, ip: str, port: int = None, options: dict = None):
    """콘솔 모델 문자열로 드라이버 생성. 모르는 모델은 WING 으로 대체하지 않고 '미지원'으로 처리한다."""
    driver_cls = CONSOLE_REGISTRY.get(console_type)
    if driver_cls is None:
        print(f"[CONSOLES] 미지원 콘솔 모델: {console_type}", flush=True)
        driver_cls = _todo(f"'{console_type}' 은 등록되지 않은 모델입니다.")
    return driver_cls(ip, port, None, options or {})


__all__ = ["create_console_driver", "CONSOLE_REGISTRY", "VERIFIED_CONSOLES", "XR18Driver"]
