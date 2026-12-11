# 邮件草稿：发给键盘商家（邮箱见通讯录，此处不写）

> 状态：正文定稿。待填：署名、（可选）购买信息。
> 附件：`docs/screenshots/` 下的三张截图，发送时记得附上。

---

**To:** 【商家邮箱，发送时填写】
**Subject:** Feedback and a question about layer switching on your 40% keyboard

Hello,

I've been using your 40% keyboard for a while now, and it's been a great little
keyboard.

I've completely fallen for 40% keyboards, and I'd love to get more people
into them. The one stumbling block is the layers: I spent a long time
memorizing which key does what on each one, and there was nothing else to
help with that. So I wrote a small Windows tool. The idea is simple: whenever
you switch layers, a floating on-screen keyboard appears showing the layout
from your own layout file (.json), so a newcomer can see at a glance what
each key does on the current layer. I've attached a few screenshots so you
can see the effect I'm after.

Getting it to work turned out to be harder than I expected, and that's what
I'm writing about.

The first obstacle: there is no way to listen for the layer-switch key
itself. The keyboard never sends it to the PC as a key event — the firmware
handles it internally — so Windows' standard keyboard APIs never see it, and
the passive-listening approach that most on-screen keyboard tools rely on
doesn't work here.

My plan B was to go through Vial's raw HID channel and poll the keyboard's
switch matrix. That works, but it comes with a worse problem: key up/down
transitions get lost. In practice, keystrokes are swallowed, and a key
sometimes acts as if it were being held down — one press turns into a string
of repeated characters. From what I can see, the keyboard stops responding for
about a second at a time while it's being polled, even when I'm not touching
it. Polling more slowly makes this rarer, but it never goes away.

So I had an idea. If the firmware could send a harmless, rarely used key
event whenever a layer is switched on or off — one of the F13–F24 keys, for
instance — a tool like mine could simply watch for it through the standard
Windows keyboard API. No polling, and nothing that gets in the way of typing.

Unfortunately I have no way to build or flash firmware myself, so I can only
ask: does that sound feasible, perhaps as an opt-in option? Is there already
a recommended way for software on the PC to be told when the layer changes?
Or a better idea altogether? I'd really appreciate any feedback.

I'm happy to share my tool's logs or a small test script if that helps, and
I'd be glad to try out a firmware build.

Thanks a lot for your time — and for a great keyboard.

Best regards,
【Your name】
【Purchase info, optional】

---

Technical details, in case they're useful for your firmware team:

- Keyboard: the 40% model I bought from you, used over USB. The
  tool talks to the Vial raw HID interface (usage page 0xFF60, usage 0x61)
  with standard 32-byte reports.
- It only reads the switch matrix, using the standard VIA command
  id_switch_matrix_state (02 03). It never writes the keymap or the EEPROM.
- With a 100 ms poll interval, about 1.5% of the requests went unanswered
  over one long session; at its worst the keyboard went silent every few
  seconds. Each episode lasts about a second, and the first one I logged
  happened while no key was pressed.
- Requests that don't read the matrix almost never trigger this; reading the
  matrix does.

---

## 附件清单（发送前核对）

| 文件 | 内容 |
| --- | --- |
| `docs/screenshots/layer4_fn.jpg` | 按住 Fn 键时弹出 Layer 4（USB/蓝牙/2.4G 模式与灯效键），MO(4) 键帽高亮 |
| `docs/screenshots/layer2_lt.jpg` | 按住 LT2 切层键时弹出 Layer 2（数字符号层），按下的键蓝色高亮 |
| `docs/screenshots/layer5_tg.jpg` | TG 切换后的 Layer 5（小键盘层），标题提示"已切换，再按一次关闭" |
| `docs/screenshots/bug_single_press_repeats.gif` | 问题实拍：只按一次键，持续输出一长串字符 |
| `docs/screenshots/bug_press_swallowed.gif` | 问题实拍：键已按下（浮窗已高亮），字符却没有出现 |

两个 GIF 与正文"keystrokes are swallowed / one press turns into a string of
repeated characters"两句话直接对应，建议一并附上（各约 250 KB）。

## 发送前待确认

- 【Your name】署名
- 【Purchase info, optional】购买信息（订单号/购买渠道，可不填）
- "吞键、一按出一串字符"是按你的实际体验写的，确认符合经历
- 三张 JPG 为浮窗界面截图、两个 GIF 为问题实拍，均无个人信息
