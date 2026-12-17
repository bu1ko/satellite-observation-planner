// The globe and its pins use inverse and forward orthographic projections.
const rad = Math.PI / 180;
const clamp = (x, min, max) => Math.max(min, Math.min(max, x));
let texture;

async function loadMap() {
    const image = new Image();
    image.src = new URL("app/static/blue-marble-july.jpg", document.baseURI);
    await image.decode();
    const map = document.createElement("canvas");
    map.width = 2700;
    map.height = 1350;
    const ctx = map.getContext("2d");
    ctx.drawImage(image, 0, 0, map.width, map.height);
    return ctx.getImageData(0, 0, map.width, map.height);
}

function drawEarth(ctx, map, view, radius) {
    const {width, height} = ctx.canvas;
    const frame = ctx.createImageData(width, height);
    const pixels = frame.data;
    const sin = Math.sin(view.lat), cos = Math.cos(view.lat);
    const offset = 0.5 + view.lon / (2 * Math.PI);
    for (let j = 0; j < height; j++) {
        const y = (height / 2 - j - 0.5) / radius;
        if (Math.abs(y) >= 1) continue;
        const half = Math.sqrt(1 - y*y) * radius;
        const start = Math.max(0, Math.ceil(width / 2 - half - 0.5));
        const stop = Math.min(width, width / 2 + half - 0.5);
        for (let i = start; i < stop; i++) {
            const x = (i + 0.5 - width / 2) / radius;
            const z = Math.sqrt(Math.max(0, 1 - x*x - y*y));
            const u = offset + Math.atan2(x, z*cos - y*sin) / (2 * Math.PI);
            const v = 0.5 - Math.asin(clamp(y*cos + z*sin, -1, 1)) / Math.PI;
            const tx = Math.floor((u - Math.floor(u)) * map.width);
            const ty = Math.min(map.height - 1, Math.floor(v * map.height));
            const source = 4 * (ty * map.width + tx);
            const dest = 4 * (j * width + i);
            // Soft studio illumination and atmospheric scattering at the limb.
            const light = 0.4 + 0.85 * Math.max(0, -0.48*x + 0.48*y + 0.74*z);
            const rim = (1 - z) ** 3;
            pixels[dest] = map.data[source] * light + 40*rim;
            pixels[dest+1] = map.data[source+1] * light + 10 + 150*rim;
            pixels[dest+2] = map.data[source+2] * light + 22 + 210*rim;
            pixels[dest+3] = 255;
        }
    }
    ctx.putImageData(frame, 0, 0);
}

function project(city, view, cx, cy, radius) {
    const lat = city.lat * rad, lon = city.lon * rad - view.lon;
    const depth = Math.cos(lat) * Math.cos(lon);
    return {
        x: cx + radius * Math.cos(lat) * Math.sin(lon),
        y: cy - radius * (Math.sin(lat)*Math.cos(view.lat) - depth*Math.sin(view.lat)),
        z: Math.sin(lat)*Math.sin(view.lat) + depth*Math.cos(view.lat),
        city
    };
}

// Give adjacent cities separate clickable names, even when their pins nearly coincide.
function placeLabel(pin, pins, boxes, width, height) {
    const w = pin.city.width, h = 27;
    const side = pin.x < width / 2 ? -1 : 1;
    for (const dy of [0, -30, 30, -60, 60, -90, 90, -120, 120]) {
        for (const direction of [side, -side]) {
            const x = clamp(pin.x + direction*(w/2 + 19), w/2 + 4, width - w/2 - 4);
            const y = pin.y + dy;
            if (y < 17 || y > height - 17 || (x - w/2 < 52 && y < 141)) continue;
            if (boxes.some(b => Math.abs(b.x - x) < (w + b.w)/2 + 5 && Math.abs(b.y - y) < h + 3)) continue;
            if (pins.some(p => Math.abs(p.x - x) < w/2 + 6 && Math.abs(p.y - y) < h/2 + 6)) continue;
            return {x, y, w};
        }
    }
}

export default function cityGlobe({parentElement, data, setTriggerValue}) {
    // Streamlit may reuse the shadow root across updates without unmounting it.
    parentElement.querySelector(".stage")?.dispose();
    // An initial camera target is not a selection, even for the city at the center.
    const target = data.cities.find(c => c.name === (data.selected ?? data.home));
    const stage = document.createElement("div");
    stage.className = "stage";
    const host = parentElement.host ?? parentElement;
    host.removeAttribute("data-globe-moving");
    const en = data.english;
    stage.innerHTML = `
        <canvas tabindex="0" aria-label="${en ? 'City globe. Drag or use arrow keys to rotate.' : '城市地球仪，拖动或使用方向键旋转'}"></canvas>
        <div class="tools">
            <button aria-label="${en ? 'Zoom in' : '放大地球'}" title="${en ? 'Zoom in' : '放大'}">+</button>
            <button aria-label="${en ? 'Zoom out' : '缩小地球'}" title="${en ? 'Zoom out' : '缩小'}">−</button>
            <button>◎</button>
        </div>
        <span class="status">${en ? 'Loading globe…' : '正在加载地球仪…'}</span>
        <span class="credit">NASA · Blue Marble</span>`;
    parentElement.appendChild(stage);
    const canvas = stage.querySelector("canvas");
    const ctx = canvas.getContext("2d");
    const status = stage.querySelector(".status");
    const [plus, minus, center] = stage.querySelectorAll(".tools button");
    center.title = data.selected ? (en ? "Center on selected city" : "回到选中城市")
                                 : (en ? "Reset view" : "重置视角");
    center.setAttribute("aria-label", center.title);
    const view = parentElement.view || {lon: target.lon*rad, lat: target.lat*rad, zoom: 1};
    parentElement.view = view;
    let map, drag, frame, tween, visible = [], disposed = false;

    const cities = data.cities.map(city => {
        const label = document.createElement("button");
        label.className = "city";
        const split = city.name.lastIndexOf(" ");
        label.textContent = en ? city.name.slice(0, split) : city.name.slice(split + 1);
        label.title = en ? label.textContent : city.name;
        label.setAttribute("aria-label", label.title);
        label.setAttribute("aria-pressed", String(city.name === data.selected));
        label.onclick = () => choose(city);
        stage.appendChild(label);
        const width = label.offsetWidth;
        label.hidden = true;
        return {...city, label, width};
    });

    function choose(city) {
        if (city.name === data.selected) focusCity();
        else setTriggerValue("city", city.name);
    }

    function focusCity() {
        const delta = target.lon*rad - view.lon;
        const distance = Math.atan2(Math.sin(delta), Math.cos(delta));
        if (Math.hypot(distance, target.lat*rad - view.lat) < 1e-8) {
            drawSoon();
            return;
        }
        host.toggleAttribute("data-globe-moving", !!data.selected);
        tween = {start: performance.now(), lat: view.lat, lon: view.lon, distance};
        drawSoon();
    }

    function drawSoon() {
        if (!frame && map && !disposed) frame = requestAnimationFrame(draw);
    }

    function draw(now) {
        frame = null;
        if (tween) {
            const t = Math.min(1, (now - tween.start) / 460);
            const f = t*t*(3 - 2*t);
            view.lon = tween.lon + tween.distance*f;
            view.lat = tween.lat + (target.lat*rad - tween.lat)*f;
            if (t === 1) {
                tween = null;
                host.removeAttribute("data-globe-moving");
            }
            else drawSoon();
        }
        const w = stage.clientWidth, h = stage.clientHeight;
        if (!w || !h) return;
        const r = Math.min(w, h) * 0.455 * view.zoom;
        // Limit work while dragging the large globe, then redraw at full resolution.
        const scale = drag || tween ? Math.min(1, 480 / Math.min(w,h)) : Math.min(devicePixelRatio, 2);
        canvas.width = Math.round(w * scale);
        canvas.height = Math.round(h * scale);
        drawEarth(ctx, map, view, r * scale);
        status.hidden = true;
        ctx.scale(scale, scale);
        ctx.beginPath();
        ctx.arc(w/2, h/2, r, 0, 2*Math.PI);
        ctx.strokeStyle = "#75dcffab";
        ctx.lineWidth = 1.5;
        ctx.shadowBlur = 16;
        ctx.shadowColor = "#4fbfff";
        ctx.stroke();
        ctx.shadowBlur = 0;
        visible = cities.map(c => project(c, view, w/2, h/2, r))
            .filter(p => p.z > 0 && p.x > 3 && p.x < w-3 && p.y > 3 && p.y < h-3)
            .sort((a,b) => b.z - a.z);
        // The panel starts 28px from the central pin, below it on small screens.
        const focused = data.selected && !host.hasAttribute("data-globe-moving");
        const narrow = w <= 760;
        const boxes = [];
        const labeled = new Set();
        for (const pin of visible) {
            const selected = pin.city.name === data.selected;
            const width = pin.city.width;
            const box = focused && selected
                ? {x: narrow ? pin.x : pin.x - width/2 - 18, y: narrow ? pin.y - 34 : pin.y, w:width}
                : placeLabel(pin, visible, boxes, w, h);
            if (!box) continue;
            if (focused && !selected && (narrow ? box.y + 14 > h/2 + 24 : box.x + box.w/2 > w/2 + 24)) continue;
            boxes.push(box);
            const label = pin.city.label;
            labeled.add(label);
            label.hidden = false;
            label.style.left = box.x + "px";
            label.style.top = box.y + "px";
            ctx.beginPath();
            ctx.moveTo(pin.x, pin.y);
            ctx.lineTo(box.x, box.y);
            ctx.strokeStyle = selected ? "#60ffdf" : "#dcf0ffad";
            ctx.lineWidth = 1;
            ctx.stroke();
        }
        if (focused) {
            ctx.beginPath();
            ctx.moveTo(w/2, h/2);
            ctx.lineTo(w/2 + (narrow ? 0 : 28), h/2 + (narrow ? 28 : 0));
            ctx.strokeStyle = "#60ffdf";
            ctx.lineWidth = 2;
            ctx.stroke();
        }
        for (const city of cities) city.label.hidden = !labeled.has(city.label);
        for (const {x,y,city} of [...visible].reverse()) {
            const active = city.name === data.selected;
            if (focused && !active && Math.hypot(x - w/2, y - h/2) < 12) continue;
            ctx.beginPath();
            ctx.arc(x, y, active ? 5 : 3.5, 0, 2*Math.PI);
            ctx.fillStyle = active ? "#62ffdf" : "#ffcf86";
            ctx.strokeStyle = "#031b32";
            ctx.lineWidth = 3;
            ctx.stroke();
            ctx.fill();
        }
    }

    function zoom(factor) {
        view.zoom = clamp(view.zoom * factor, 0.75, 5);
        drawSoon();
    }
    plus.onclick = () => zoom(1.4);
    minus.onclick = () => zoom(1/1.4);
    center.onclick = () => { view.zoom = 1; focusCity(); };
    function dismissPanel() {
        if (!data.selected) return;
        host.setAttribute("data-globe-moving", "");
        setTriggerValue("dismiss", true);
    }
    canvas.onkeydown = e => {
        const shifts = {ArrowUp:[0,1], ArrowDown:[0,-1], ArrowLeft:[-1,0], ArrowRight:[1,0]};
        const shift = shifts[e.key];
        if (!shift) return;
        e.preventDefault();
        tween = null;
        view.lon += shift[0]*rad*15/view.zoom;
        view.lat = clamp(view.lat + shift[1]*rad*15/view.zoom, -Math.PI/2, Math.PI/2);
        dismissPanel();
        drawSoon();
    };
    canvas.onpointerdown = e => {
        if (!e.isPrimary || e.button !== 0) return;
        canvas.setPointerCapture(e.pointerId);
        drag = {x:e.clientX, y:e.clientY, lon:view.lon, lat:view.lat, moved:false};
    };
    canvas.onpointermove = e => {
        if (!drag || !e.isPrimary) return;
        const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        if (!drag.moved && Math.hypot(dx,dy) < 4) return;
        tween = null;
        if (data.selected && !drag.moved) host.setAttribute("data-globe-moving", "");
        drag.moved = true;
        const radius = Math.min(stage.clientWidth, stage.clientHeight)*0.455*view.zoom;
        view.lon = drag.lon - dx/radius;
        view.lat = clamp(drag.lat + dy/radius, -Math.PI/2, Math.PI/2);
        drawSoon();
    };
    canvas.onpointerup = e => {
        if (!drag || !e.isPrimary) return;
        if (!drag.moved) {
            const dist = p => Math.hypot(p.x-e.offsetX, p.y-e.offsetY);
            const pin = visible.filter(p => dist(p) <= 10).sort((a,b) => dist(a)-dist(b))[0];
            if (pin) choose(pin.city);
        } else dismissPanel();
        drag = null;
        drawSoon();
    };
    canvas.onpointercancel = () => {
        if (drag?.moved) dismissPanel();
        drag = null;
        drawSoon();
    };
    const resize = new ResizeObserver(drawSoon);
    resize.observe(stage);
    if (data.selected) focusCity();
    texture ??= loadMap();
    texture.then(result => {
        if (disposed) return;
        map = result;
        // Show the map and translated pins as soon as the texture is ready.
        draw(performance.now());
    }).catch(() => {
        if (disposed) return;
        texture = null;
        host.removeAttribute("data-globe-moving");
        status.textContent = en ? "Could not load the map. Choose a city from the list." : "地表图加载失败，请通过城市列表选择。";
    });
    stage.dispose = () => {
        disposed = true;
        resize.disconnect();
        cancelAnimationFrame(frame);
        stage.remove();
    };
    return stage.dispose;
}
