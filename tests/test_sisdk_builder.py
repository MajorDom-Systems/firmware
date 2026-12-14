import importlib.util
import sys
import types
from pathlib import Path

from tools.common import ROOT

# The SiSDK 2025.6.3 CPC UART template as a part without a board generates it: the pin tool's defines commented out.
UNCONFIGURED = """\
#define SL_CPC_DRV_UART_INST_BAUDRATE              115200
#define SL_CPC_DRV_UART_INST_FLOW_CONTROL_TYPE     usartHwFlowControlNone
// <<< sl:start pin_tool >>>
#warning "CPC USART peripheral not configured"
// #define SL_CPC_DRV_UART_INST_PERIPHERAL                 USART0
// #define SL_CPC_DRV_UART_INST_PERIPHERAL_NO              0
//
// #define SL_CPC_DRV_UART_INST_TX_PORT                    gpioPortD
// #define SL_CPC_DRV_UART_INST_TX_PIN                     13
// #define SL_CPC_DRV_UART_INST_RX_PORT                    gpioPortD
// #define SL_CPC_DRV_UART_INST_RX_PIN                     14
// #define SL_CPC_DRV_UART_INST_CTS_PORT                   gpioPortD
// #define SL_CPC_DRV_UART_INST_CTS_PIN                    13
// #define SL_CPC_DRV_UART_INST_RTS_PORT                   gpioPortD
// #define SL_CPC_DRV_UART_INST_RTS_PIN                    14
// <<< sl:end pin_tool >>>
"""


def builder() -> types.ModuleType:
    """build.py runs in the builder image, which alone has pygbl."""
    sys.modules.setdefault("pygbl", types.SimpleNamespace(GBL3EraseProg=0, GBL3Image=0, GBL3Metadata=0, build_application_gbl3=0))
    spec = importlib.util.spec_from_file_location("sisdk_build", ROOT / "builder/silabs-sisdk/build.py")
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def test_a_part_without_a_board_gets_its_cpc_uart_pins(tmp_path: Path):
    (tmp_path / "config").mkdir()
    header = tmp_path / "config/sl_cpc_drv_uart_usart_inst_config.h"
    header.write_text(UNCONFIGURED)
    pins = {"peripheral": "USART0", "tx": "PA06", "rx": "PA05", "cts": "PB01", "rts": "PB00"}

    builder().configure(tmp_path, {"build": {"pins": pins}, "serial": {"baud": 460800, "flow": "rtscts"}})

    text = header.read_text()
    assert "#warning" not in text and "// #define" not in text
    for define in ("BAUDRATE 460800", "FLOW_CONTROL_TYPE usartHwFlowControlCtsAndRts", "PERIPHERAL USART0", "PERIPHERAL_NO 0",
                   "TX_PORT gpioPortA", "TX_PIN 6", "RX_PIN 5", "CTS_PORT gpioPortB", "CTS_PIN 1", "RTS_PIN 0"):  # fmt: skip
        name, value = define.split()
        assert f"#define SL_CPC_DRV_UART_INST_{name}" in text and text.split(f"_INST_{name} ")[1].split("\n")[0].strip() == value


def test_the_product_id_goes_into_the_app_properties(tmp_path: Path):
    """The SkyConnect's bootloader rejects an app whose product ID isn't Nabu Casa's."""
    (tmp_path / "config").mkdir()
    (tmp_path / "config/sl_cpc_drv_uart_usart_inst_config.h").write_text(UNCONFIGURED)
    properties = tmp_path / "config/app_properties_config.h"
    properties.write_text("#define SL_APPLICATION_PRODUCT_ID             { 0 }\n")
    build = {"product_id": "e9926794bb2c4ec89f36d9c6794a81fb", "pins": {}}

    builder().configure(tmp_path, {"build": build, "serial": {"baud": 460800, "flow": "rtscts"}})

    assert properties.read_text().split("PRODUCT_ID")[1].strip() == "{ 0xe9, 0x92, 0x67, 0x94, 0xbb, 0x2c, 0x4e, 0xc8, 0x9f, 0x36, 0xd9, 0xc6, 0x79, 0x4a, 0x81, 0xfb }"


def test_the_metadata_names_the_stack_versions():
    package = {"sdk": {"version": "2025.6.3"}, "stack": {"openthread": "SL-OPENTHREAD/2.7.3.0_GitHub-fb0446f53", "cpc": "4.7.1"},
               "build": {"fw_type": "rcp-uart-802154"}, "serial": {"baud": 460800}}  # fmt: skip

    metadata = builder().metadata(package)

    assert metadata["cpc_version"] == "4.7.1" and metadata["ot_rcp_version"] == "SL-OPENTHREAD/2.7.3.0_GitHub-fb0446f53"
    assert metadata["baudrate"] == 460800 and metadata["sdk_version"] == "2025.6.3"
