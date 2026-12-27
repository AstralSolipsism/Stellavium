# Stellavium

> *The profound yearning for a celestial coalescence, where beneath the canopy of stars, you whisper to the night the name of one whom you know is written in the quiet chambers of destiny.*

## 接入游戏

游戏是独立 Cargo 包，带自己的锁文件、可执行入口、`project/manifest.json`、`assets/` 和 `jackdaw.toml`。可参照 `samples/sandbox`。用 Cargo 路径或固定修订引入 `stellavium`，关闭依赖默认特性，像样板一样分别转发 `dev`（游戏默认）、`import`、`desktop`。使用与 SDK 相同的 Bevy 版本并关闭 Bevy 默认特性。多程序包用 `package.default-run` 选定入口，Jackdaw 的 package 指向游戏包。

```rust
use bevy::prelude::*;

#[derive(Component, Default, Reflect)]
#[reflect(Component, Default)]
struct Orbit { radius: f32 }

#[derive(Clone)]
struct Game;

impl Plugin for Game {
    fn build(&self, app: &mut App) {
        app.register_type::<Orbit>();
    }
}

fn main() -> Result<AppExit> {
    stellavium::run(Game)
}
```

用完整类型路径在 BSN 中引用组件。公共机制从 `stellavium::core` 引用，场景中沿用 `stellavium_core` 类型路径。插件会在无窗口导入和回放时重新装配，图形相关系统需按特性启用。样板的集成测试演示了如何用 `Project::import` 在两个世界核对游戏行为。

## Stellavium Hub

从可信发行渠道下载对应系统的目录包，完整解压，双击 `Stellavium Hub`（Windows 为 `Stellavium Hub.exe`）。Windows 需要 WebView2，Linux 需要 GTK 3、WebKitGTK 4.1、Zenity 和可用的桌面文件管理器（含 `xdg-open`）。请安装 Git，通过系统 Git 客户端配置提交身份和远端凭据。只打开可信工程，使用可信的制品源。

1. 在「添加项目」中新建到空目录、导入本机工程或克隆远端。新建会展开随包的 SDK 快照和独立锁文件，包名固定为 `game`，无需安装 Python、Rust 或另取引擎仓库。
2. 挂载只读成品目录，或指定拉取源和独立缓存。可稍后绑定。扫描目录核对 GLB 和 PNG，确认改名后再写入清单。缺失项会保留。HTTPS 源按已有清单拉取。
3. 预览会先检查上游并在工作区干净时快进，随后核验匹配的预编译程序或本地编译。本地编译、编辑和导出需要 Rust。在「工具链」中检测或选择 Jackdaw。提交前核对文件和目标。冲突时可将改动另存到远端新分支 `hub/<project>-changes`。断网时按提示选择离线继续，仍需完整的本地输入。
4. 导出时选取工程外的输出位置。将生成的程序、清单、场景和成品目录一起分发。Hub 更新通过发行渠道获取，替换完整目录包即可。

Hub 和 CLI 默认共用用户数据目录下的 `Stellavium/projects.json`。Windows 使用 LocalAppData，Linux 使用 XDG 数据目录（默认 `~/.local/share`），macOS 使用 `~/Library/Application Support`。编辑器路径单独保存在 `settings.json`。下方 CLI 示例显式隔离登记表，CLI 覆盖不作用于 Hub，CLI 启动也不会自动同步 Git。

维护者可手动运行或通过发布触发 `Hub packages`，从对应系统的工作流制品获取压缩包。在目标系统装好该工作流锁定的 PyInstaller、pywebview 和构建依赖后，执行 `python -m tools.ci.bundle ../hub` 生成到仓外新目录。可用 `--sdk <本地检出目录>` 选择快照来源，或用 `--template-only` 单独制备模板。离线复验前请预取第三方依赖。

## 本机选择与启动

在工具仓库执行以下命令，需要 Python 3.11+。示例中的路径变量由调用者指定。成品目录由系统提供，标准只读源支持目录或 HTTPS 基址。凭据与挂载全由外部管理。

```sh
export STELLAVIUM_REGISTRY="$PWD/.stellavium/projects.json"
STELLAVIUM_COOKED="$LAB_COOKED" STELLAVIUM_BUILDS="$LAB_BUILDS" python3 -m tools.launch register lab samples/sandbox
STELLAVIUM_COOKED="$GAME_CACHE" STELLAVIUM_SOURCE="$GAME_SOURCE" python3 -m tools.launch register game "$GAME_DIR"
python3 -m tools.launch use lab
python3 -m tools.launch list
python3 -m tools.launch --check
python3 -m tools.launch
python3 -m tools.launch use game
python3 -m tools.launch --assets pull --check
STELLAVIUM_COOKED="$LAB_COOKED" python3 -m tools.launch --project samples/sandbox --check
```

登记时记录该次指定的来源，重复登记同名项会整体替换。列表中的星号表示当前选择。直指目录只影响本次，不读取登记。运行时环境变量可显式覆盖来源，可选的 `STELLAVIUM_PROJECT` 用于核对清单标识。登记、缓存、成品与制品请保存在 Git 之外。

| 命令 | 输入和结果 |
|---|---|
| `python3 -m tools.launch` | 默认挂载 `STELLAVIUM_COOKED` 并本地构建。加 `--assets pull` 时把该目录用作可写缓存，从 `STELLAVIUM_SOURCE` 增量拉取。 |
| 加 `--editor` | 设置 `STELLAVIUM_EDITOR` 为 Jackdaw 程序路径。在目标工程打开入口 BSN，待类型提取完成后编辑并保存。PIE 和独立窗口共用同一工程。 |
| 加 `--check` | 验证清单及全部成品的字节数与 SHA-256，导入并回放入口场景。 |
| 加 `--package` | 指定新的 `STELLAVIUM_OUTPUT`，校验游戏发布图，离线导出，构建仅开 desktop 的正式程序。 |
| `python3 -m tools.ci.build "$GAME_DIR"` | 可信构建机将该游戏的开发程序和匹配记录放入 `STELLAVIUM_OUTPUT`。 |
| `python3 -m tools.launch --build prebuilt` | 在同平台、同架构提供对应工程源码、路径依赖与 `STELLAVIUM_BUILDS`。匹配并核验制品，无需安装 Rust。仅用于独立运行。 |
