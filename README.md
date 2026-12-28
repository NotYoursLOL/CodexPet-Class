# CodexPet 同学版

<img src="src/dragon.png" width="100" alt="GPT 白龙娘头像" align="right">

在 Windows 10/11 x64 上查看 Codex 任务进度与剩余时间。应用图标和封面使用 GPT 白龙娘，悬浮窗与贴边栏保留大肥鱼动画。每台电脑独立记录和校准，统计留在本机。独立非官方工具。

[下载 Windows 版](https://github.com/NotYoursLOL/CodexPet-Class/releases/latest) · [提交反馈](https://github.com/NotYoursLOL/CodexPet-Class/issues/new/choose) · [查看已有问题](https://github.com/NotYoursLOL/CodexPet-Class/issues)

## 一句话安装

将这句话发给 Windows 上的 Codex。

> 请从 https://github.com/NotYoursLOL/CodexPet-Class 的最新 Release 下载并核验 Windows 安装包，按 README 安装桌宠和全局 codex-pet-progress Skill，保留已有规则、仅在本机记录估时，验证桌面快捷方式和数据记录，并告诉我如何反馈。

### 已安装旧版

从右键菜单退出同学版，下载并校验最新的 Windows ZIP，在新目录解压后运行 Install.cmd。使用源码的同学在 main 分支执行 `git pull --ff-only` 后重新运行 Install.cmd，会自动重新编译。保留原安装目录即可沿用估时记录和设置。

### 安装与自检

1. 确认系统有支持 pythonw.exe 的 Python 3.10+ 和 Codex。下载最新正式版中名称以 `-Windows.zip` 结尾的文件和 `SHA256SUMS.txt`，用 PowerShell 的 `Get-FileHash -Algorithm SHA256` 核对 ZIP 与清单一致。若不一致，停止安装。
2. 解压到新的临时目录，阅读 `progress.md` 和 `install.py`。在解压出的 CodexPet-Class 目录中运行 `.\Install.cmd`。已有同学版运行时先从桌宠菜单退出再更新。安装会在当前用户的 Codex 配置中添加全局进度规则，不需要管理员权限。
3. 验证桌面快捷方式、Skill 文件和 AGENTS.md 中的标记段，确认进程从安装目录启动、timing 目录出现 turns.sqlite3。不要打印会话或数据库内容。首次安装后新开会话才能验证阶段上报。点击头像可查看统计并反馈。

也可手动下载、核对、解压后双击 Install.cmd。安装依赖 Windows 自带的 Windows PowerShell、.NET Framework，无需额外 Python 包。源码安装会从 src 编译。

- 默认装到 `%LOCALAPPDATA%\CodexPet-Class`，桌面生成 **CodexPet Class** 快捷方式。首次安装自动启动，以后双击启动。
- 使用 CODEX_HOME 或用户目录下的 .codex，加入 skills/codex-pet-progress/SKILL.md 和 AGENTS.md 标记段。已有同名自定义规则时停止，避免覆盖。新开 Codex 会话使配置生效。
- 验证时让 Codex 在新会话检查一个文件。等任务完成后点击头像，查看是否产生有效样本。短于轮询间隔的任务可能没有预测。
- 点击卡片打开项目列表，右键菜单支持贴边、返回顶部和退出。

## 怎么反馈

点击头像或右键选择「估时统计与反馈」，选择问题类型，写下任务场景和现象，按需勾选附上统计。点「复制并打开 GitHub 反馈页」会复制文字并在浏览器中打开相应模板。用 GitHub 账号登录，填写标题，粘贴并核对后自行提交。反馈对仓库读者可见，请勿附上日志、项目路径、对话或账号信息。没有 GitHub 账号或不想公开时，可另存 TXT 私发给邀请你测试的同学。

- [估时和分类偏差](https://github.com/NotYoursLOL/CodexPet-Class/issues/new?template=prediction.md)
- [安装或程序故障](https://github.com/NotYoursLOL/CodexPet-Class/issues/new?template=bug.md)
- [功能建议和其他反馈](https://github.com/NotYoursLOL/CodexPet-Class/issues/new?template=suggestion.md)

统计按每个有效任务首次记录的剩余时间计算，最多取最近 100 轮。误差为预测与扣除已识别等待后的实际剩余秒数之差的绝对值。±30 秒命中率表示误差不超过 30 秒的占比。分类来自阶段计划或自动判断。勾选后会附上窗口所示分类统计和最近一轮估时，默认不勾选。不要填写敏感信息。

## 本地数据与卸载

桌宠运行时会在本机读取 Codex 会话及未压缩归档、会话索引、活动库和桌面日志，用于识别任务、预测和校准。安装目录 timing 中可能含有项目路径、标题、会话标识与估时记录。不会自动上传。不要把运行目录、配置备份或数据库发给别人。

卸载时先退出同学版，删除桌面 CodexPet Class 快捷方式，从 AGENTS.md 中移除 codexpet-class:start 至 codexpet-class:end 的完整标记段，移除同学版安装的 Skill。最后按需备份数据并删除同学版安装目录。避免用安装前的备份覆盖后来修改的其他规则。

## 贡献

请先 Fork 仓库，在自己的分支提交修改，再向本仓库的 main 分支发起 Pull Request。维护者会在合并前审核改动。

在源码目录执行 `powershell -NoProfile -File .\Build.ps1` 构建，执行 `python -X utf8 -m unittest discover` 测试。提交 PR 时给出复现步骤和测试结果，仅使用合成样本。图标来源与提示词见 [ARTWORK.md](ARTWORK.md)。

维护者运行 `python -X utf8 package_release.py` 构建 ZIP，仓库标识来自 repository.txt。
