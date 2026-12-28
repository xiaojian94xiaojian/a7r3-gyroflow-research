# Credits & Open-Source Licenses

This repository is licensed under the **GNU General Public License v3.0 (GPL-3.0)** (see [LICENSE](LICENSE)).

It contains **zero** proprietary Sony firmware binaries, libraries, or extracted assets—only original C/Python research tools, pure-RAM modules, and clean-room interoperability memory offset notes verified on Sony ILCE-7RM3 (A7R III, official FW 3.10).

## Acknowledgments

- **[a7r3-ram-extension-menu](https://github.com/Kevin2651486613/a7r3-ram-extension-menu)** (GPL-3.0): Freestanding ARMv7-A `a7r3_sys` syscall layer, pure-RAM `dlopen` injection loader (`deploy_ram.py`), and verified A7R3 v3.10 `viewUnified2.so` (`isMovieRecording` / `m00b`) and `libInfraFsys.so` / `libInfraMediaCommon.so` (`pf2_*` / `MC_TNTFS_*`) SD-card interoperability offsets.
- **[Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE)** (MIT): Foundational Sony USB Service Mode / Senser protocol research.
- **[prism-research](https://github.com/h2002/prism-research)** / Sony CXD90045 community: Motion sensor path analysis (`ACTSENS_R_I` vs `sMod GMV` vs IBIS) that saved extensive trial-and-error.
- **[Gyroflow](https://github.com/gyroflow/gyroflow)** (GPL-3.0): Open-source `.gcsv` v1.3 telemetry specification and GPU optical-flow reference verification.
