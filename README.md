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
