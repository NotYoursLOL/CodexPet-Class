## CodexPet 任务进度

在这台电脑运行需要工具的任务时，使用 codex-pet-progress。在 PowerShell 中先运行 `{{CMD}} plan 类别 阶段:权重 ...`，每完成一个阶段立即调用 `{{CMD}} step 已完成数`。如需返工，在 step 命令后加 `--remaining rework:2 test:2 finish:1` 等剩余步骤。最后保留 finish 给本轮结束事件。只提交阶段代码、权重与累计完成数。

类别可选 code、debug、review、research、content、audio、other。阶段可选 inspect、research、design、edit、create、build、test、rework、finish，权重取 1 到 4 的整数。纯文字即时回复、用户限制工具或本机进度命令失败时，继续当前任务。用户想反馈时引导点击桌宠头像查看统计、复制并打开 GitHub 反馈页或另存为文件私发，不自动发送。
