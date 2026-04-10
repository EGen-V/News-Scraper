import asyncio
from playwright.async_api import async_playwright
from playwright_stealth import Stealth

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context()
        page = await context.new_page()
        await Stealth().apply_stealth_async(page)
        response = await page.goto("https://www.reuters.com/sitemap_index.xml")
        print(response.status)
        body = await response.body()
        print(len(body))
        print(body[:200].decode("utf-8"))
        await browser.close()

asyncio.run(main())
