"""Command line: `ankiauto build notes.md --profile politics`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .version import API_VERSION, APP_VERSION
from .config import PROVIDER_PRESETS, ConfigError, config_path, load_config, write_user_config
from .llm import request_headers
from .models import Card, ChunkResult, Drop
from .profiles import PROFILES, get_profile, model_instructions
from .service import BuildError, build_cards, slugify


def _setup_stdio() -> None:
    """Leave Windows consoles alone; they decode through the active code page.

    Forcing UTF-8 on a TTY makes Chinese show up as mojibake in cmd/PowerShell,
    because the console still decodes bytes as GBK. Only pin UTF-8 when the
    stream is redirected, where no console code page applies.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            if sys.platform == "win32" and stream.isatty():
                continue
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except Exception:
            pass


def cmd_build(args: argparse.Namespace) -> int:
    get_profile(args.profile)
    try:
        cfg = load_config(
            {
                "provider": args.provider,
                "model": args.model,
                "base_url": args.base_url,
                "api_key": args.api_key,
                "chunk_size": args.chunk_size,
                "concurrency": args.concurrency,
            }
        )
    except ConfigError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    cfg["mock"] = args.mock
    paths = [Path(p) for p in args.inputs]
    output = Path(args.output) if args.output else None

    try:
        outcome = build_cards(
            paths,
            args.profile,
            cfg,
            deck=args.deck,
            fmt=args.format,
            output=output,
            limit=args.limit,
            dry_run=args.dry_run,
            no_cache=args.no_cache,
            cache_root=Path.cwd(),
            notify=_cli_notify,
        )
    except BuildError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return exc.code

    if args.dry_run:
        print(f"{len(outcome.chunks)} 块，科目 {outcome.profile.name}，每块上限 {cfg['chunk_size']} 字符")
        for chunk in outcome.chunks[: args.limit or len(outcome.chunks)]:
            head = chunk.text[:160].replace("\n", " ")
            print(f"  {chunk.label:<24} {len(chunk.text):>6} 字符  {head}…")
        return 0

    if not outcome.accepted:
        print("错误：没有卡通过校验", file=sys.stderr)
        _print_drop_summary(outcome.dropped)
        return 1

    _print_summary(outcome.accepted, outcome.dropped, outcome.results, outcome.elapsed, outcome.failures)

    if args.report:
        report = {
            "profile": outcome.profile.name,
            "deck": outcome.deck_name,
            "model": outcome.cfg["model"],
            "chunks": len(outcome.results),
            "cards": len(outcome.accepted),
            "dropped": [
                {
                    "reason": drop.reason,
                    "kind": drop.card.kind,
                    "front": drop.card.front or drop.card.fields.get("lemma", ""),
                    "source": drop.card.source,
                }
                for drop in outcome.dropped
            ],
            "outputs": [str(path) for path in outcome.outputs],
        }
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告：{args.report}")

    for path in outcome.outputs:
        print(f"已写出：{path}（{path.stat().st_size / 1024:.1f} KB）")
    return outcome.exit_code


def _cli_notify(event: dict) -> None:
    """Keep the CLI's familiar per-chunk output while the shared engine runs."""
    if event.get("type") != "chunk_done":
        return
    if event["status"] == "failed":
        print(f"  [{event['index']}/{event['total']}] {event['label']}：模型调用失败 — {event['error']}", file=sys.stderr)
    else:
        note = "（缓存）" if event.get("cached") else ""
        print(f"  [{event['index']}/{event['total']}] {event['label']}：{event['kept']} 张，丢弃 {event['dropped']}{note}")


def _print_drop_summary(dropped: list[Drop]) -> None:
    if not dropped:
        return
    reasons: dict[str, int] = {}
    for drop in dropped:
        reasons[drop.reason] = reasons.get(drop.reason, 0) + 1
    print("丢弃原因：", file=sys.stderr)
    for reason, count in sorted(reasons.items(), key=lambda item: -item[1]):
        print(f"  {count:>3}  {reason}", file=sys.stderr)


def _print_summary(
    cards: list[Card], dropped: list[Drop], results: list[ChunkResult], elapsed: float, failures: int
) -> None:
    cached = sum(1 for result in results if result.cached)
    print(f"\n{len(cards)} 张卡，来自 {len(results)} 块，缓存命中 {cached}，耗时 {elapsed:.1f}s")
    if failures:
        print(f"{failures} 块失败；重跑会复用已成功的块")
    _print_drop_summary(dropped)
    if cards:
        print("\n前几张：")
        for card in cards[:5]:
            print("  " + card.summary())


def cmd_web(args: argparse.Namespace) -> int:
    from .web import serve

    try:
        return serve(port=args.port, open_browser=not args.no_browser)
    except OSError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


def cmd_profiles(_: argparse.Namespace) -> int:
    for name, profile in PROFILES.items():
        print(f"{name:<9} {profile.title}")
        print(f"          卡片类型：{', '.join(profile.kinds)}")
    return 0


def cmd_prompt(args: argparse.Namespace) -> int:
    profile = get_profile(args.profile)
    if profile.name == "politics":
        from .politics_pipeline import cards_prompt, plan_prompt

        print("--- 第一阶段：知识盘点与卡型路由（不制卡）---")
        print(plan_prompt())
        print("\n--- 第二阶段：按计划制卡（不筛选）---")
        print(cards_prompt())
        return 0
    print(profile.prompt())
    print("\n--- 输出格式 ---")
    print(model_instructions(profile))
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    provider = args.provider or "deepseek"
    preset = PROVIDER_PRESETS.get(provider)
    if not preset:
        print(f"unknown provider; choose: {', '.join(PROVIDER_PRESETS)}", file=sys.stderr)
        return 2
    values = {
        "base_url": args.base_url or preset["base_url"],
        "model": args.model or preset["model"],
    }
    path = write_user_config(provider, values)
    print(f"已写入 {path}")
    print(f"provider={provider} model={values['model'] or '（未设置）'} base_url={values['base_url']}")
    print("\n下一步：把 key 放进环境变量，例如")
    print(f"  set {preset['key_env']}=...        :: PowerShell: $env:{preset['key_env']}=\"...\"")
    print("  ankiauto build notes.md --profile stem --dry-run")
    return 0


def cmd_qbank(args: argparse.Namespace) -> int:
    from .extract import PDFError, pdf_to_text
    from .qbank import build as build_bank
    from .qbank import parse as parse_bank

    texts: list[str] = []
    for raw in args.inputs:
        path = Path(raw)
        if not path.exists():
            print(f"错误：找不到文件：{path}", file=sys.stderr)
            return 2
        if path.suffix.lower() == ".pdf":
            try:
                texts.append(pdf_to_text(path, "bank"))
            except PDFError as exc:
                print(f"错误：{exc}", file=sys.stderr)
                return 2
        else:
            texts.append(path.read_text(encoding="utf-8", errors="replace"))

    cards = parse_bank("\n".join(texts))
    if not cards:
        print("错误：没解析出任何「题目 + 答案」", file=sys.stderr)
        return 1

    deck = args.deck or f"{Path(args.inputs[0]).stem}·题库"
    out = Path(args.output) if args.output else Path(slugify(deck) + ".apkg")
    csv_path = out.with_suffix(".csv") if args.csv else None
    build_bank(cards, deck, out, csv_path)

    choice = sum(1 for card in cards if card.kind == "choice")
    subjective = [len(card.back) for card in cards if card.kind == "subjective"]
    print(f"{len(cards)} 张卡（选择 {choice}，主观 {len(cards) - choice}）→ {out}")
    if subjective:
        subjective.sort()
        print(f"主观题背面长度：中位数 {subjective[len(subjective) // 2]}，最长 {subjective[-1]}")
    return 0


def cmd_providers(_: argparse.Namespace) -> int:
    print(f"{'提供商':<14}{'key 环境变量':<22}{'默认 base_url'}")
    for name, preset in sorted(PROVIDER_PRESETS.items()):
        print(f"{name:<14}{preset['key_env']:<22}{preset['base_url']}")
        print(f"{'':<14}默认模型：{preset['model'] or '（必须用 --model 指定）'}")
    print("\n任何 OpenAI 兼容端点都能接：--provider openai --base-url <你的>/v1 --model <id>")
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    import urllib.error
    import urllib.request

    try:
        cfg = load_config(
            {
                "provider": args.provider,
                "model": args.model or "probe",
                "base_url": args.base_url,
                "api_key": args.api_key,
            }
        )
    except ConfigError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if not cfg["base_url"]:
        print("错误：这个 provider 没有 base_url，请加 --base-url", file=sys.stderr)
        return 2
    url = cfg["base_url"].rstrip("/") + "/models"
    request = urllib.request.Request(url, headers=request_headers(cfg))
    if cfg["api_key"]:
        request.add_header("Authorization", f"Bearer {cfg['api_key']}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        print(f"错误：{url} 返回 HTTP {exc.code}（检查 key 和 base_url）", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"错误：无法连接 {url}：{exc}", file=sys.stderr)
        return 1

    items = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        print("错误：/models 返回的结构看不懂", file=sys.stderr)
        return 1
    ids = sorted({str(item.get("id")) for item in items if isinstance(item, dict) and item.get("id")})
    if not ids:
        print("网关没有返回任何模型 id")
        return 1
    for model_id in ids:
        print(model_id)
    print(f"\n共 {len(ids)} 个模型，来自 {url}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ankiauto", description="笔记转 Anki 卡片：理工 / 思政 / 语言三套科目规则。")
    parser.add_argument(
        "--version",
        action="version",
        version=f"AnkiAuto v{APP_VERSION} (CLI)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="把材料转成牌组（调用模型）")
    build.add_argument("inputs", nargs="+", help="Markdown/文本，或 PDF/DOCX/PPTX")
    build.add_argument("--profile", "-p", required=True, choices=sorted(PROFILES), help="科目规则")
    build.add_argument("--deck", "-d", default=None, help="牌组名（默认 <文件名>·<科目>）")
    build.add_argument("--format", "-f", default="apkg", choices=["apkg", "csv", "both"], help="输出格式")
    build.add_argument("--output", "-o", default=None, help="输出路径（只出单一格式时用）")
    build.add_argument("--provider", default=None, choices=sorted(PROVIDER_PRESETS), help="内置提供商")
    build.add_argument("--model", "-m", default=None, help="模型 id")
    build.add_argument("--base-url", default=None, help="OpenAI 兼容端点，需带 /v1")
    build.add_argument("--api-key", default=None, help="不推荐：改用 ankiauto-key.cmd run")
    build.add_argument("--chunk-size", type=int, default=None, help="每次模型调用的字符数")
    build.add_argument("--concurrency", type=int, default=None, help="同时处理的分块数（1–8，默认 3）")
    build.add_argument("--limit", type=int, default=None, help="只跑前 N 块（试水）")
    build.add_argument("--dry-run", action="store_true", help="只看切块，不调用模型")
    build.add_argument("--mock", action="store_true", help="离线假数据，用于演示和测试")
    build.add_argument("--no-cache", action="store_true", help="忽略缓存强制重跑")
    build.add_argument("--report", default=None, help="把运行报告写成 JSON")
    build.set_defaults(func=cmd_build)

    profiles = sub.add_parser("profiles", help="列出科目规则")
    profiles.set_defaults(func=cmd_profiles)

    providers = sub.add_parser("providers", help="列出内置提供商、默认模型和 key 变量")
    providers.set_defaults(func=cmd_providers)

    models = sub.add_parser("models", help="问网关它供应哪些模型 id")
    models.add_argument("--provider", default=None, choices=sorted(PROVIDER_PRESETS))
    models.add_argument("--base-url", default=None)
    models.add_argument("--model", default=None, help="占位参数，兼容已保存的配置")
    models.add_argument("--api-key", default=None)
    models.set_defaults(func=cmd_models)

    qbank = sub.add_parser("qbank", help="题库转 .apkg（不调用模型）")
    qbank.add_argument("inputs", nargs="+", help="PDF / MD / TXT，内容需含题目和【答案】")
    qbank.add_argument("--deck", "-d", default=None, help="牌组名")
    qbank.add_argument("--output", "-o", default=None, help="输出路径")
    qbank.add_argument("--csv", action="store_true", help="同时写一份 CSV 供审阅")
    qbank.set_defaults(func=cmd_qbank)

    prompt = sub.add_parser("prompt", help="打印某个科目的提示词")
    prompt.add_argument("profile", choices=sorted(PROFILES))
    prompt.set_defaults(func=cmd_prompt)

    web = sub.add_parser("web", help="启动本地网页界面（浏览器操作）")
    web.add_argument(
        "--version",
        action="version",
        version=f"AnkiAuto v{APP_VERSION} (Web · API v{API_VERSION})",
    )
    web.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765，被占用时自动顺延；0 表示随机空闲端口）")
    web.add_argument("--no-browser", action="store_true", help="只启动服务，不自动打开浏览器")
    web.set_defaults(func=cmd_web)

    init = sub.add_parser("init", help="写一份用户配置文件")
    init.add_argument("--provider", default="deepseek", choices=sorted(PROVIDER_PRESETS))
    init.add_argument("--model", default=None)
    init.add_argument("--base-url", default=None)
    init.set_defaults(func=cmd_init)

    return parser


def main(argv: list[str] | None = None) -> int:
    _setup_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
