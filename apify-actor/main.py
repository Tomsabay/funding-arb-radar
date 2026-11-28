import asyncio
from apify import Actor
from scanner import run_full_scan


async def main() -> None:
    async with Actor:
        inp = await Actor.get_input() or {}
        min_apr = float(inp.get("minApr", 20.0))
        max_results = int(inp.get("maxResults", 50))
        include_poly = bool(inp.get("includePolymarket", True))

        snap = run_full_scan()
        arbs = [r for r in snap["arbs"] if r["net_apr"] >= min_apr][:max_results]
        for row in arbs:
            row["record_type"] = "funding_arb"
            await Actor.push_data(row)
        # Pay-Per-Event charge hook (configured in Apify Store PPE console)
        try:
            await Actor.charge("arb-opportunity", count=len(arbs))
        except Exception:
            pass

        if include_poly:
            for m in snap["polymarket"][:20]:
                m["record_type"] = "polymarket_market"
                await Actor.push_data(m)


if __name__ == "__main__":
    asyncio.run(main())
