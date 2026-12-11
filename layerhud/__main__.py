import argparse
import sys

from .app import run


def main():
    parser = argparse.ArgumentParser(
        prog="LayerHUD",
        description="QMK/Vial 分层键盘悬浮显示 (按住层键弹出该层键位)")
    parser.add_argument("--json", help="Vial 备份 JSON 路径")
    parser.add_argument("--screenshot",
                        help="离屏渲染到 PNG 后退出（不需要键盘）")
    parser.add_argument("--layer", type=int,
                        help="screenshot 模式的目标层")
    parser.add_argument("--geometry", choices=("grid", "device"), default="grid",
                        help="screenshot 模式：键宽按网格还是按键盘定义")
    parser.add_argument("--pressed",
                        help="screenshot 模式模拟按下 ‘行:列,行:列’")
    parser.add_argument("--demo", action="store_true",
                        help="模拟按键演示（不需要键盘，约 8 秒后退出）")
    args = parser.parse_args()
    sys.exit(run(sys.argv, args))


if __name__ == "__main__":
    main()
