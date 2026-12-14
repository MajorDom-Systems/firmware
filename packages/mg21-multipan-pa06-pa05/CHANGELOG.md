# mg21-multipan-pa06-pa05

## 1.0.1
- Carry Nabu Casa's product ID: the SkyConnect's bootloader rejected 1.0.0 before writing anything.
- The GBL metadata names the CPC and OpenThread versions.

## 1.0.0
- First release: the SiSDK 2025.6.3 multi-PAN RCP for the SkyConnect, in step with the multiprotocol host image (cpcd 4.7.1, CPC protocol v6). Nabu Casa's builder dropped its SkyConnect multi-PAN build after gsdk 4.4.4, which no SiSDK cpcd talks to. Its hand-built twin passed the full cage regression and ran the SDK runtime's multi-PAN border router (Zigbee coordinator, Thread leader).
