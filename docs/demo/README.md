# CS61C · 为什么一条 sw 指令要把偏移量拆成两半？

[中文首页](../../README.zh-CN.md) · [English README](../../README.md) · [原视频 11.5](https://www.youtube.com/watch?v=JmxA8jF-LME)

> 从已完成的 CS61C 第 11 讲（5 段，约 52 分 36 秒）中节选并重排。这里把长文、双语字幕、复习题和概念页放在一起，方便在 GitHub 上直接试读。

https://github.com/user-attachments/assets/96610076-f081-40c8-93e8-dc625f6bce16

全英文画面，纯音乐伴奏。前半段重演对话与工具调用，后半段展示 Obsidian 中的英文示例笔记，用动画串起第 7 讲和第 11 讲的概念。

## 先看一处字幕与画面的分歧

[03:06 的英文字幕](https://www.youtube.com/watch?v=JmxA8jF-LME&t=186s)里出现了 “base register x4”。先在下面的课件上找两处证据，判断计算地址时该读哪个寄存器。

[![CS61C 第 11.5 节，sw x14, 8(x2) 的 S 格式编码](cs61c-sw.jpg)](https://www.youtube.com/watch?v=JmxA8jF-LME&t=211s)

*视频原帧 · [03:31](https://www.youtube.com/watch?v=JmxA8jF-LME&t=211s) · UC Berkeley CS61C，Garcia、Nikolić。原图未修改，保留画面所示 CC BY-NC-SA 标识，项目 MIT 许可不涵盖课程素材。*

<details>
<summary>展开前后双语字幕，核对讲师如何读这张图</summary>

| 时间 | 英文字幕 | 结合画面的中文翻译 |
| --- | --- | --- |
| [03:23](https://www.youtube.com/watch?v=JmxA8jF-LME&t=203s) | And we have a source register. rs1 is 2-- that's our base. | 这里有个源寄存器，rs1 的编号是 2，它提供基址。 |
| [03:30](https://www.youtube.com/watch?v=JmxA8jF-LME&t=210s) | rs2 is our content, and then we need to form our immediate. We need to form our offset out of two parts of the immediate. | rs2 提供要写入的内容。接下来要把立即数的两段拼成偏移量。 |
| [03:41](https://www.youtube.com/watch?v=JmxA8jF-LME&t=221s) | The lower 5 bits are here. They're going to contain a value of 8. The upper seven bits are in the upper, in the topmost, 7 bits of the instruction. | 低 5 位在这里，值是 8。高 7 位放在整条指令的最高 7 位。 |

</details>

**画面观察**　汇编写着 `sw x14, 8(x2)`。再看下方的二进制编码，`rs1` 字段是 `00010`，即 2。两处都指向 **x2**。[03:23 的字幕](https://www.youtube.com/watch?v=JmxA8jF-LME&t=203s)也支持这个读法。单凭这几行无法确定早先的 x4 来自口误还是转写错误。

## 从数据流推回指令格式

**课程内容**　[00:30](https://www.youtube.com/watch?v=JmxA8jF-LME&t=30s) 读这条指令，先问两个问题。写到哪里？取出 x2 的值，加上 8 个字节。写入什么？取出 x14 的低 32 位。两个寄存器都要读，写入的目标却是内存。

| 指令 | 读哪些寄存器 | 写到哪里 | 需要哪些字段 |
| --- | --- | --- | --- |
| `lw x14, 8(x2)` | x2 | x14 | 基址 rs1、目的 rd、偏移 |
| `sw x14, 8(x2)` | x2 和 x14 | 地址为 x2 内容加 8 的内存 | 基址 rs1、数据 rs2、偏移 |

[01:45](https://www.youtube.com/watch?v=JmxA8jF-LME&t=105s) 如果照搬加载指令的 I 格式，第二个源寄存器没有固定的位置。把两条指令排在一起，矛盾就清楚了。

| 格式 | 位 31–25 | 位 24–20 | 位 19–15 | 位 14–12 | 位 11–7 | 位 6–0 |
| --- | --- | --- | --- | --- | --- | --- |
| I · lw | imm[11:5] | **imm[4:0]** | rs1 | funct3 | **rd** | opcode |
| S · sw | imm[11:5] | **rs2** | rs1 | funct3 | **imm[4:0]** | opcode |

[02:20](https://www.youtube.com/watch?v=JmxA8jF-LME&t=140s) S 格式把位 24–20 留给 rs2。恰好存储操作用不到目的寄存器 rd，它空出的 5 位正好容纳偏移量的低 5 位。**保持寄存器编号的位置固定，移动偏移量的一部分。**

**辅助推断**　从处理器的角度看，这样排布让译码器可以从固定位置取出两个源寄存器编号。代价是生成地址时要把分散的两段接起来。读上图时，把 `0000000` 和 `01000` 拼成 `000000001000`，就得到了 8。

## 合上课件试一次

**补充例子**　把指令改成 `sw x14, -8(x2)`。假设 x2 保存的是 `0x1000`，哪两个字段会变？写到哪个地址？

<details>
<summary>查看推导与最容易算错的一步</summary>

1. 先用完整的 12 位表示 −8，得到 4096 − 8 = 4088，即 `111111111000`。
2. 再切成高 7 位 `1111111` 和低 5 位 `11000`。两个寄存器编号保持不变。
3. 解码时先拼接，再对整个 12 位数做符号扩展。有效地址为 `0x1000 - 8 = 0x0FF8`。

低 5 位单独看是 24。若把 24 直接加到基址，说明你漏掉了高 7 位提供的信息。

</details>

## 回到 Obsidian 的同一个概念页

**Immediate · 立即数** 是直接编码在指令里的常量。下面按原知识库的两条回链整理，点击时间可回到对应课程。

- [Lec07.4 · 00:45](https://www.youtube.com/watch?v=vGIEgP2ZZP8&t=45s)　从使用者看，`addi` 可以把一个小常量直接写进指令。
- [Lec11.3 · 03:50](https://www.youtube.com/watch?v=EtLGVuSFwkU&t=230s)　从编码看，I 格式为普通算术立即数留出连续的 12 位。
- [本节 · 03:31](https://www.youtube.com/watch?v=JmxA8jF-LME&t=211s)　再看 S 格式，常量仍有 12 位，存放位置却变了。

下次读一条陌生指令，先列出它读什么、写什么，再去找每个操作数占了哪些位。
