const { createServer } = require('node:net');
const { readFile } = require('node:fs/promises');
const { homedir } = require('node:os');
const { join } = require('node:path');

const origin = 'https://partners.coupang.com';
const route = '/#affiliate/ws/link-to-any-page';
const shortLink = /^https:\/\/link\.coupang\.com\/a\/[A-Za-z0-9]+$/;
const playwrightPath = process.env.PLAYWRIGHT_PATH || 'playwright';

async function connect(chromium) {
    const activePort = join(homedir(), 'Library/Application Support/Google/Chrome/DevToolsActivePort');
    let addressReadDenied = false;
    const info = await readFile(activePort, 'utf8').catch(error => {
        addressReadDenied = ['EPERM', 'EACCES'].includes(error.code);
        return '';
    });
    const [port, path] = info.trim().split(/\r?\n/);
    if (/^\d+$/.test(port) && Number(port) > 0 && Number(port) <= 65535
        && /^\/devtools\/browser\/[\w-]+$/.test(path)) {
        const browser = await chromium.connectOverCDP(`ws://127.0.0.1:${port}${path}`, { timeout: 30000 })
            .catch(() => null);
        if (browser) return browser;
    }
    return chromium.connectOverCDP('http://127.0.0.1:9222', { timeout: 2500 })
        .catch(() => { throw new Error(addressReadDenied ? 'cdp-address-denied' : 'cdp-unavailable'); });
}

async function shorten(browser, destination) {
    const url = new URL(destination);
    if (url.origin !== 'https://www.coupang.com' || !/^\/(np\/search|vp\/products\/\d+)$/.test(url.pathname)) {
        throw new Error('invalid-destination');
    }
    let page;
    try {
        const context = browser.contexts().find(context =>
            context.pages().some(page => page.url().startsWith(origin + '/')));
        if (!context) throw new Error('partners-tab-unavailable');
        page = await context.newPage();
        page.setDefaultTimeout(5000);
        const response = await page.goto(origin + route, { waitUntil: 'domcontentloaded', timeout: 8000 });
        if (response?.status() >= 400 || !page.url().startsWith(origin + '/')) {
            throw new Error('partners-page-unavailable');
        }
        const generate = page.getByRole('button', { name: '링크 생성', exact: true });
        await generate.waitFor();
        const fields = page.locator('input:visible:not([readonly]):not([disabled])');
        const byUrl = fields.and(page.locator('input[type=url], input[placeholder*="URL" i]'));
        const field = await byUrl.count() ? byUrl : fields.and(page.locator('input[type=text],input:not([type])'));
        await field.fill(destination);
        await generate.click();
        const result = await page.waitForFunction(pattern => {
            const re = new RegExp(pattern);
            for (const el of document.querySelectorAll('input,textarea,a,span,p,div')) {
                if (!el.getClientRects().length) continue;
                const value = (el.value || el.textContent || '').trim();
                if (re.test(value)) return value;
                if (el instanceof HTMLAnchorElement && re.test(el.href)) return el.href;
            }
            return null;
        }, shortLink.source, { timeout: 7000 });
        return await result.jsonValue();
    } finally {
        await page?.close({ runBeforeUnload: false }).catch(() => {});
    }
}

async function serve(browser) {
    const socketPath = join(__dirname, 'data', 'partners.sock');
    process.umask(0o177);
    let busy = false;
    const server = createServer(socket => {
        let request = '';
        socket.setTimeout(30000, () => socket.destroy());
        socket.on('error', () => {});
        socket.on('data', chunk => {
            request += chunk.toString('utf8');
            if (request.length > 8192) return socket.destroy();
            const end = request.indexOf('\n');
            if (end === -1) return;
            socket.pause();
            if (busy) return socket.end('\n');
            busy = true;
            shorten(browser, request.slice(0, end)).then(link => {
                socket.end(shortLink.test(link) ? link + '\n' : '\n');
            }).catch(() => socket.end('\n')).finally(() => { busy = false; });
        });
    });
    await new Promise((resolve, reject) => {
        server.once('error', reject);
        server.listen(socketPath, resolve);
    });
    process.stdout.write('쿠팡 파트너스 연결 대기 완료\n');
    await new Promise(resolve => {
        const stop = () => server.close(resolve);
        browser.once('disconnected', stop);
        process.once('SIGTERM', stop);
        process.once('SIGINT', stop);
        if (!browser.isConnected()) stop();
    });
}

async function main() {
    const { chromium } = require(playwrightPath);
    const browser = await connect(chromium);
    try {
        if (process.argv[2] === '--serve') {
            await serve(browser);
        } else {
            const link = await shorten(browser, process.argv[2]);
            if (!shortLink.test(link)) throw new Error('link-generation-failed');
            process.stdout.write(link + '\n');
        }
    } finally {
        await browser.close().catch(() => {});
    }
}

main().catch(error => {
    const known = ['cdp-unavailable', 'cdp-address-denied', 'partners-tab-unavailable', 'partners-page-unavailable', 'invalid-destination'];
    process.stderr.write((known.includes(error.message) ? error.message : 'link-generation-failed') + '\n');
    process.exitCode = 1;
});
