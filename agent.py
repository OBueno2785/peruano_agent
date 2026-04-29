"""
Agente El Peruano - Extrae y resume decretos publicados relacionados con MEF o ProInversión
"""

import asyncio
import os
import sys
from datetime import date
from anthropic import Anthropic
from playwright.async_api import async_playwright

# ─── Configuración ────────────────────────────────────────────────────────────
KEYWORDS = [
    "MEF",
    "Ministerio de Economía",
    "Ministerio de Economia",
    "ProInversión",
    "Proinversión",
    "PROINVERSIÓN",
    "PROINVERSION",
]
BASE_URL = "https://busquedas.elperuano.pe/normaslegales/"
SCROLL_ROUNDS = 6          # cuántas veces hace scroll hacia abajo
SCROLL_PAUSE_MS = 2500     # ms de espera entre scrolls
OUTPUT_FILE = f"resumen_peruano_{date.today()}.txt"

client = Anthropic()


# ─── 1. Scraping ──────────────────────────────────────────────────────────────
async def scrape_decrees() -> list[dict]:
    """Abre El Peruano, hace scroll y extrae decretos relevantes."""
    decrees: list[dict] = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        )
        page = await context.new_page()

        print(f"[1/4] Abriendo {BASE_URL} ...")
        try:
            await page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30_000)
        except Exception as e:
            print(f"  ⚠ No se pudo cargar la página: {e}")
            await browser.close()
            return []

        # Scroll progresivo para activar lazy-loading
        print(f"[2/4] Haciendo scroll ({SCROLL_ROUNDS} veces)...")
        prev_height = 0
        for i in range(SCROLL_ROUNDS):
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await page.wait_for_timeout(SCROLL_PAUSE_MS)
            curr_height = await page.evaluate("document.body.scrollHeight")
            print(f"  scroll {i+1}/{SCROLL_ROUNDS}  altura={curr_height}px")
            if curr_height == prev_height:
                print("  → no hay más contenido, deteniendo scroll")
                break
            prev_height = curr_height

        # Intentar varios selectores según la estructura del sitio
        print("[3/4] Extrayendo normas...")
        selectors = [
            ".listNormas li",
            ".list-normas li",
            ".norma-item",
            "ul.listNorm li",
            ".contenedorListado li",
            "article.norma",
            ".itemNorma",
        ]

        items = []
        for sel in selectors:
            items = await page.query_selector_all(sel)
            if items:
                print(f"  selector '{sel}' → {len(items)} elementos")
                break

        if not items:
            # Fallback: capturar todo el texto de la página
            print("  Selectores específicos no funcionaron; usando texto completo de la página.")
            body_text = await page.inner_text("body")
            lines = [l.strip() for l in body_text.splitlines() if l.strip()]
            for line in lines:
                if any(kw.lower() in line.lower() for kw in KEYWORDS):
                    decrees.append({"texto": line, "link": ""})
        else:
            for item in items:
                text = (await item.inner_text()).strip()
                if any(kw.lower() in text.lower() for kw in KEYWORDS):
                    link = ""
                    anchor = await item.query_selector("a")
                    if anchor:
                        href = await anchor.get_attribute("href") or ""
                        link = href if href.startswith("http") else f"https://busquedas.elperuano.pe{href}"
                    decrees.append({"texto": text, "link": link})

        await browser.close()

    print(f"  → {len(decrees)} decreto(s) con palabras clave MEF/ProInversión")
    return decrees


# ─── 2. Resumen con Claude ─────────────────────────────────────────────────────
def summarize_decrees(decrees: list[dict]) -> str:
    """Envía los decretos a Claude Opus 4.6 y obtiene un resumen ejecutivo."""
    if not decrees:
        return (
            "No se encontraron decretos relacionados con MEF o ProInversión "
            "en la edición actual de El Peruano.\n"
            f"URL consultada: {BASE_URL}"
        )

    # Preparar el texto de los decretos
    items_text = "\n\n".join(
        f"[{i+1}] {d['texto']}" + (f"\n    Fuente: {d['link']}" if d["link"] else "")
        for i, d in enumerate(decrees)
    )

    print(f"[4/4] Resumiendo {len(decrees)} decreto(s) con Claude Sonnet 4.6...")

    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=4096,
        thinking={"type": "adaptive"},
        system=(
            "Eres un analista experto en normativa peruana y finanzas públicas. "
            "Analizas decretos y resoluciones publicados en El Peruano con precisión "
            "y claridad. Respondes siempre en español, de forma estructurada."
        ),
        messages=[
            {
                "role": "user",
                "content": (
                    f"A continuación hay {len(decrees)} decreto(s)/norma(s) publicado(s) hoy "
                    f"en El Peruano que mencionan al MEF (Ministerio de Economía y Finanzas) "
                    f"o a ProInversión:\n\n"
                    f"{items_text}\n\n"
                    "Por favor proporciona:\n"
                    "1. **Resumen ejecutivo** de cada norma (2-3 oraciones por ítem)\n"
                    "2. **Tipo de norma** (Decreto Supremo, Resolución Ministerial, etc.)\n"
                    "3. **Impacto principal** en términos de política económica o inversión\n"
                    "4. **Temas agrupados** si hay normas relacionadas entre sí\n"
                    "5. **Conclusión**: los 3 puntos más importantes del día\n\n"
                    "Usa formato Markdown con encabezados claros."
                ),
            }
        ],
    )

    for block in response.content:
        if block.type == "text":
            return block.text
    return "(sin respuesta de texto)"


# ─── 3. Main ──────────────────────────────────────────────────────────────────
async def main() -> None:
    print("=" * 62)
    print("  AGENTE EL PERUANO — MEF / ProInversión")
    print(f"  Fecha: {date.today()}")
    print("=" * 62)

    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit(
            "\nERROR: Define la variable de entorno ANTHROPIC_API_KEY antes de ejecutar.\n"
            "  Windows CMD:   set ANTHROPIC_API_KEY=sk-ant-...\n"
            "  PowerShell:    $env:ANTHROPIC_API_KEY='sk-ant-...'\n"
        )

    decrees = await scrape_decrees()
    summary = summarize_decrees(decrees)

    print("\n" + "=" * 62)
    print("  RESUMEN")
    print("=" * 62)
    print(summary)

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        f.write(f"# Resumen El Peruano — MEF / ProInversión\n")
        f.write(f"**Fecha:** {date.today()}\n\n")
        f.write(summary)

    print(f"\n✓ Resumen guardado en: {OUTPUT_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
