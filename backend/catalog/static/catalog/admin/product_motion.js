document.addEventListener('DOMContentLoaded', () => {
    const root = document.getElementById('product-motion');
    const field = name => document.getElementById('id_motion_' + name);
    if (!root || !field('base')) return;
    const stage = root.firstElementChild;
    const [base, piece] = stage.querySelectorAll('img');
    const button = root.querySelector('button');
    const message = root.querySelector('[role=status]');
    let moved = false;

    function render() {
        const ready = [base, piece].every(img => img.complete && img.naturalWidth);
        stage.hidden = !ready;
        button.disabled = !ready;
        message.textContent = ready ? '' : ' Выберите оба изображения для просмотра.';
        if (!ready) return;
        const [x, y, size, dx, dy] = ['x', 'y', 'size', 'dx', 'dy'].map(
            name => Number(field(name).value)
        );
        const left = Math.min(0, x + dx);
        const top = Math.min(0, y + dy);
        const width = Math.max(100, x + size + Math.max(0, dx)) - left;
        const height = Math.max(100, y + size + Math.max(0, dy)) - top;
        const scale = 100 / Math.max(width, height);
        const ox = (100 - width * scale) / 2 - left * scale;
        const oy = (100 - height * scale) / 2 - top * scale;
        function place(img, px, py, w) {
            img.hidden = false;
            Object.assign(img.style, {
                position: 'absolute', width: w * scale + '%', height: 'auto',
                left: ox + px * scale + '%', top: oy + py * scale + '%',
            });
        }
        place(base, 0, 0, 100);
        place(piece, x, y, size);
        piece.style.transform = moved && size > 0
            ? 'translate(' + 100 * dx / size + '%, ' + 100 * dy / size + '%)'
            : 'none';
        piece.style.filter = moved ? 'drop-shadow(0 4px 3px #24100230)' : 'none';
        button.textContent = moved ? 'Вернуть кусочек' : 'Отодвинуть кусочек';
    }

    if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        piece.style.transition = 'transform 260ms ease-out, filter 260ms ease-out';
    }
    for (const [name, img] of [['base', base], ['piece', piece]]) {
        const input = field(name);
        const clear = document.getElementById('motion_' + name + '-clear_id');
        let objectUrl;
        function refresh() {
            if (objectUrl) URL.revokeObjectURL(objectUrl);
            objectUrl = input.files[0] && URL.createObjectURL(input.files[0]);
            const src = objectUrl || (!clear?.checked && root.dataset[name]);
            if (src) img.src = src;
            else img.removeAttribute('src');
            render();
        }
        img.onload = img.onerror = render;
        input.addEventListener('change', refresh);
        clear?.addEventListener('change', refresh);
        refresh();
    }
    for (const name of ['x', 'y', 'size', 'dx', 'dy']) {
        field(name).addEventListener('input', render);
    }
    button.addEventListener('click', () => {
        moved = !moved;
        render();
    });
});
