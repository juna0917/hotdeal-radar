const origin = 'https://partners.coupang.com/';
const route = '#affiliate/ws/link-to-any-page';
const bridge = 'http://127.0.0.1:8765';
let polling = false;

async function poll() {
    if (polling) return;
    polling = true;
    try {
        const { token } = await chrome.storage.local.get('token');
        if (!token) return;
        const headers = { 'X-Bridge-Token': token };
        const response = await fetch(bridge + '/jobs/next?ext=ready', { headers });
        if (response.status === 204) return;
        if (!response.ok) throw new Error('bridge_http');
        const job = await response.json();
        let result;
        try {
            result = { ok: true, shortUrl: await createLink(job.url) };
        } catch (error) {
            result = { ok: false, error: error.message };
        }
        const submitted = await fetch(bridge + '/jobs/' + encodeURIComponent(job.id) + '/result', {
            method: 'POST', headers: { ...headers, 'Content-Type': 'application/json' },
            body: JSON.stringify(result),
        });
        if (!submitted.ok) throw new Error('bridge_http');
        await chrome.storage.local.set({ status: result.ok ? '발급 완료' : '발급 실패: ' + result.error });
    } catch {
        await chrome.storage.local.set({ status: '레이더 작업 대기 중' });
    } finally {
        polling = false;
    }
}

async function createLink(destination) {
    const url = new URL(destination);
    if (url.origin !== 'https://www.coupang.com' || !/^\/(np\/search|vp\/products\/\d+)$/.test(url.pathname)) {
        throw new Error('bad_url');
    }
    const tabs = await chrome.tabs.query({ url: origin + '*' });
    if (!tabs.length) throw new Error('partners_tab_missing');
    const ready = tabs.find(tab => tab.url === origin + route && !tab.discarded);
    const tab = ready || await chrome.tabs.create({ windowId: tabs[0].windowId, url: origin + route, active: false });
    try {
        const deadline = Date.now() + 12000;
        while (Date.now() < deadline) {
            const current = await chrome.tabs.get(tab.id);
            if (current.status === 'complete' && !current.pendingUrl) {
                if (!current.url?.startsWith(origin)) throw new Error('not_logged_in');
                const [result] = await chrome.scripting.executeScript({
                    target: { tabId: tab.id }, func: generateFromPage, args: [destination],
                });
                if (!result.result?.link) throw new Error(result.result?.error || 'no_short_link');
                return result.result.link;
            }
            await new Promise(resolve => setTimeout(resolve, 250));
        }
        throw new Error('tab_timeout');
    } finally {
        if (!ready) await chrome.tabs.remove(tab.id).catch(() => {});
    }
}

async function generateFromPage(destination) {
    const short = /^https:\/\/link\.coupang\.com\/a\/[A-Za-z0-9]+$/;
    function waitFor(read, timeout) {
        return new Promise(resolve => {
            const finish = value => {
                observer.disconnect();
                clearInterval(interval);
                clearTimeout(deadline);
                resolve(value);
            };
            const check = () => {
                const value = read();
                if (value) finish(value);
            };
            const observer = new MutationObserver(check);
            const interval = setInterval(check, 250);
            const deadline = setTimeout(() => finish(null), timeout);
            observer.observe(document.documentElement, { childList: true, subtree: true, attributes: true, characterData: true });
            check();
        });
    }
    if (/access denied/i.test(document.title)) return { error: 'blocked' };
    if (location.hash !== '#affiliate/ws/link-to-any-page') return { error: 'easy_link_route' };
    let hasButton = false;
    let hasInput = false;
    const controls = await waitFor(() => {
        const button = [...document.querySelectorAll('button,[role=button],input[type=button],input[type=submit]')]
            .find(el => [el.textContent, el.value, el.getAttribute('aria-label')]
                .some(label => /링크\s*생성/.test(label || '')));
        const fields = [...document.querySelectorAll('input:not([readonly]):not([disabled]),textarea:not([readonly]):not([disabled])')]
            .filter(el => ['text', 'url', 'search', 'textarea'].includes(el.type));
        const input = fields.find(el => el.type === 'url'
            || /URL|coupang\.com/i.test(el.placeholder || '')
            || /^https:\/\/www\.coupang\.com\//.test(el.value || ''))
            || (fields.length === 1 ? fields[0] : null);
        hasButton = Boolean(button);
        hasInput = Boolean(input);
        return input && button ? { input, button } : null;
    }, 10000);
    if (!controls) {
        if (!document.querySelector('input') && !document.querySelector('button')) {
            return { error: 'easy_link_page_empty' };
        }
        return { error: hasButton ? 'easy_link_input' : hasInput ? 'easy_link_button' : 'easy_link_controls' };
    }

    const { input, button } = controls;
    const proto = input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(input, destination);
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
    if (!(await waitFor(() => !button.disabled && button.getAttribute('aria-disabled') !== 'true', 2500))) {
        return { error: 'easy_link_submit_disabled' };
    }
    function links() {
        return [...document.querySelectorAll('input,textarea,a,span,p,div')]
            .flatMap(el => [el.value, el.textContent?.trim(), el.getAttribute('href')])
            .filter(value => short.test(value || ''));
    }
    const previous = new Set(links());
    button.click();
    const link = await waitFor(() => links().find(link => !previous.has(link)), 9000);
    return link ? { link } : { error: 'no_short_link' };
}

function setup() {
    chrome.alarms.create('coupang-link-jobs', { periodInMinutes: 0.5 });
    void poll();
}
chrome.runtime.onInstalled.addListener(setup);
chrome.runtime.onStartup.addListener(setup);
chrome.alarms.onAlarm.addListener(alarm => { if (alarm.name === 'coupang-link-jobs') void poll(); });
chrome.runtime.onMessage.addListener(message => { if (message === 'poll') void poll(); });
