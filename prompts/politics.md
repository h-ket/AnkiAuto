# 思政（politics）两阶段提示词

思政生成不再把“找知识点、选卡型、写卡片”混在一次调用里，而是分两步：

1. `politics_plan.md`：先读本节原文，盘点值得学的知识点，判断价值（core / important）和风险，并说明为什么适合 point / quote / distinguish / time 中的某一种；不制卡。
2. `politics_cards.md`：只把已批准的知识点计划按指定卡型写成 Anki 卡片；不得改卡型、加知识点或编造原文。

运行 `ankiauto prompt politics` 会分别打印这两份实际使用的提示词。
