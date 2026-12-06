const status = document.getElementById('status');
async function render() {
    const state = await chrome.storage.local.get('status');
    status.textContent = state.status || '연결 파일을 선택하세요.';
}
document.getElementById('pair').addEventListener('change', async event => {
    const file = event.target.files[0];
    if (!file || file.size > 128) return;
    const token = (await file.text()).trim();
    if (!/^[A-Za-z0-9_-]{32}$/.test(token)) {
        status.textContent = '연결 파일 형식이 올바르지 않습니다.';
        return;
    }
    await chrome.storage.local.set({ token, status: '연결 설정 완료' });
    await chrome.runtime.sendMessage('poll');
    await render();
});
chrome.storage.onChanged.addListener(render);
void render();
