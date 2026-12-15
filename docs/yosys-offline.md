# 离线 Linux 服务器：Yosys + Verilator

先在离线服务器执行 `uname -sm`，记下 CPU 架构。以下固定到 YosysHQ OSS CAD Suite 的 2026-12-14 构建，避免不同批次混用。发布页和校验值：

```text
https://github.com/YosysHQ/oss-cad-suite-build/releases/tag/2026-12-14
https://github.com/YosysHQ/oss-cad-suite-build/releases/expanded_assets/2026-12-14
```

## 1. 在联网电脑上下载

选择**服务器**而非下载电脑的架构。Linux x86_64 用 x64，Linux aarch64 用 arm64。不要下载 Source code、Darwin 包或仅复制单个二进制文件。

```sh
arch=x64  # ARM Linux 改为 arm64
file=oss-cad-suite-linux-${arch}-20261214.tgz
curl -fL --retry 3 -o "$file" "https://github.com/YosysHQ/oss-cad-suite-build/releases/download/2026-12-14/$file"
```

合规转入内网：只需选中的 tgz 和本说明；项目本身另行传输。无需在离线端访问 GitHub、apt、pip 或 Docker。

## 2. 在服务器上校验、解压

在 tgz 所在目录，用 Bash 执行。目标使用新的版本目录，避免覆盖旧工具。

```bash
case "$(uname -sm)" in
 'Linux x86_64') arch=x64; sha=542d5abb7c537aca55e87cd46e0f58b4a2446012b95b46b379b1e5a6e6d34c1a ;;
 'Linux aarch64') arch=arm64; sha=646f3e47c3272cb6208a35dd067b717432f8619ebf9e4cef4b49ce0802a5d8d2 ;;
 *) echo '请核对服务器操作系统与架构'; exit 1 ;;
esac
file=oss-cad-suite-linux-${arch}-20261214.tgz
printf '%s  %s\n' "$sha" "$file" | sha256sum -c - || exit 1
base="$HOME/eda/oss-20261214"
mkdir -p "$HOME/eda" && mkdir "$base" && tar -xzf "$file" -C "$base" || exit 1
export PATH="$base/oss-cad-suite/bin:$PATH"
```

日后只需在启动主控的 shell 中设置同一条 PATH（用实际绝对目录）。不要覆盖站点全局环境；需整套 Python 环境时可在单独的 shell 中 `source "$base/oss-cad-suite/environment"`。预检进程继承 PATH，不继承商业许可证配置。使用非交互作业时同样要设置 PATH。

## 3. 冒烟测试

```sh
yosys -V
yosys -Q -m slang -p 'help read_slang'   # 层次拓扑和六个独立设计的综合需要此插件
verilator --version
iverilog -V
python3 --version
# 在 hier-de 根目录：
./uarch eda doctor
./uarch eda fast --top rr_arbiter --work "$(mktemp -d)/check" benchmarks/rr_arbiter/rtl/rr_arbiter.sv
```

在离线机验证新套件时，先运行 `python3 -B benchmarks/run_all.py --output-root "$(mktemp -d)/smoke" pulp_id_queue`，再按[完整回归说明](validation.md)执行。

`eda fast` 需要 Yosys 和 Verilator。批量 Verilator 仿真还应检查 `make` 和 C++ 编译器；`dot` 可用于生成图形。若站点禁用 home 执行，请使用管理员许可的可执行目录。出错请记录 OS、架构、工具版本和第一条诊断。仅在本机 macOS 测过框架，Linux 包需目标机验证。
