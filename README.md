# OHCG · OpenHarmony 服务卡片生成与调优平台

面向航天地面终端的课程项目。用户可以导入 CSV 遥测参数表，在画布上配置组件和告警，生成 OpenHarmony API 12 工程源码，并用仿真模型对比调优前后的表现。

## 快速开始

推荐使用 Node.js 24、npm 和 Python 3.12。在仓库根目录执行以下命令。

```sh
npm run setup
npm start
```

打开 [本地工作台](http://127.0.0.1:8080/)。Windows 也可以双击 `start.cmd`，首次启动会安装编辑器依赖并构建页面。修改前端后运行 `npm run build:editor` 再刷新浏览器。

服务默认监听本机。可通过 `OHCG_PORT` 修改端口，用 `OHCG_PYTHON` 指定 Python 可执行文件。通过 [健康检查](http://127.0.0.1:8080/api/integration/health) 查看调优模块是否可用。鸿蒙模拟器联调使用默认端口 8080。

## 试用示例

1. 在「工程管理」新建工程，进入「协议导入」，选用 [22 项遥测参数](test-data/OHCG-Station-22.csv)，核对映射并确认替换字典。
2. 在「装配画布」导入 [三卡示例](test-data/OHCG-04-Mission.json)，切换到「测控链路」并预览。另有 [十卡示例](test-data/OHCG-05-TenCards.json) 可用于测试多卡切换。
3. 在「生成 / 调优」里生成工程，查看清单，分析当前卡片并勾选优化建议。应用后可下载重新生成的源码 ZIP 和报告。

每个工程支持 1 至 10 张设计，生成和仿真时合计最多 12 个组件。预览使用模拟遥测，调优结果来自模型估算。工程保存在浏览器或工作台本机存储中，重要配置请导出备份。

## 项目结构

| 路径 | 内容 |
| --- | --- |
| [editor](editor/) | Vue 编辑器、协议导入、描述校验、画布和预览 |
| [server.js](server.js) | 一体化服务入口，连接编辑器、生成器和调优模块 |
| [generator](generator/) | 模板匹配、ArkTS 代码生成、工程装配与校验 |
| [tuning](tuning/) | Python 仿真、调优规则、报告和独立调优页面 |
| [harmonyos-emulator-app](harmonyos-emulator-app/) | HarmonyOS 工作台应用和桌面卡片 |
| [openharmony-demo](openharmony-demo/) | 独立的 OpenHarmony 原生遥测示例 |
| [tests](tests/) · [test-data](test-data/) | 集成测试、样例参数和卡片描述 |
| [artifacts](artifacts/) | 下载接口与测试使用的三个预构建未签名包 |

## 鸿蒙模拟器

Windows 下安装 DevEco Studio 并启动本地模拟器。保持 `npm start` 运行，在另一个 PowerShell 窗口执行以下命令。若工具未自动识别，可将 `DEVECO_HOME` 指向 DevEco Studio 安装目录。

```powershell
.\start-harmony-app.cmd
```

该命令安装预构建工作台。修改源码后可用 `powershell -NoProfile -ExecutionPolicy Bypass -File .\build-harmony.ps1` 重建，再执行安装命令。仅需更新 ArkWeb 页面资源时运行 `npm run build:workbench`。

桌面添加工作台卡片后，在「预览联调」中按编号同步。同步会替换目标位置的内容，想并排保留不同工程请先添加新位置。

**工程 ZIP** 包含本次生成的源码，需要自行编译和签名。**预构建 HAP** 供演示使用，不随画布设计自动重新编译。请勿提交个人签名材料。

## 测试

完成快速开始中的依赖安装和构建后，在根目录运行 `npm test`，覆盖编辑器、生成器、接口联调、对比度和自定义数据流程。

独立 Python 工作台及其测试是可选项。使用 Python 3.12 虚拟环境，在仓库根目录执行以下命令。

```sh
cd tuning
python -m pip install -r requirements-dev.txt
python -m pytest
python -m ohcg serve
```

独立调优页面默认使用 5000 端口。浏览器测试依赖本机的 Chrome 或 Edge，缺少浏览器时可能跳过。
