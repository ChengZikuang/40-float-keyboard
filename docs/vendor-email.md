# 邮件草稿：发给键盘商家（邮箱见通讯录，此处不写）

> 状态：正文定稿。待填：署名、（可选）购买信息。
> 不带附件：正文里直接给 GitHub 地址，截图和问题录像都在仓库 README 里。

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
each key does on the current layer. The project is on GitHub, with
screenshots and short screen recordings of the effect (and of the problems
below): https://github.com/ChengZikuang/40-float-keyboard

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

I'm happy to share logs, a small test script, or anything else that helps,
and I'd be glad to try out a firmware build.

Thanks a lot for your time — and for a great keyboard.

Best regards,
【Your name】
【Purchase info】
