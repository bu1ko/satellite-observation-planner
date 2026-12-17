// Installed once per results page. Only an expanded row allocates a canvas.
(() => {
    const template = document.currentScript.parentElement.querySelector("#sky-path-template");
    const en = document.documentElement.lang === "en";
    const compass = en ? ["E", "N", "W", "S"] : ["东", "北", "西", "南"];
    const rad = Math.PI / 180;
    const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

    // Azimuth runs clockwise from north. One unit is the maximum slant range.
    function enu(azimuth, elevation, radius = 1) {
        const horizontal = radius * Math.cos(elevation * rad);
        return [horizontal * Math.sin(azimuth * rad), horizontal * Math.cos(azimuth * rad),
                radius * Math.sin(elevation * rad)];
    }

    function mount(root) {
        const samples = JSON.parse(root.dataset.track);
        const peak = Number(root.dataset.peak), last = samples.length - 1;
        const stops = [0, peak, last];
        const maxRange = samples.reduce((max, s) => Math.max(max, s[3]), 0);
        const positions = samples.map(([, az, el, km]) => enu(az, el, km / maxRange));
        const yaw0 = Math.atan2(positions[last][1] - positions[0][1],
                               positions[last][0] - positions[0][0]);
        let yaw = yaw0, pitch = 25, index = peak, fresh = true, drag, timer, frame;
        const widget = template.content.firstElementChild.cloneNode(true);
        const find = selector => widget.querySelector(selector);
        const canvas = find("canvas"), ctx = canvas.getContext("2d");
        if (!ctx) return;
        const play = find(".sky-play"), slider = find("input");
        find(".sky-hint").textContent = en
            ? "Outer radius " + maxRange.toFixed(0) + " km · Drag to rotate"
            : "外圈半径 " + maxRange.toFixed(0) + " km　·　拖动旋转";
        const accent = getComputedStyle(root).getPropertyValue("--signal").trim();
        slider.max = String(last);
        const route = root.querySelector(".obs-route");
        const stopNames = Array.from(route.querySelectorAll("small"), label => label.textContent);
        const buttons = Array.from(route.children, (stop, i) => {
            const button = document.createElement("button");
            button.type = "button";
            button.append(...stop.childNodes);
            button.onclick = () => { pause(); fresh = false; select(stops[i]); };
            find(".sky-stops").append(button);
            return button;
        });
        root.replaceChildren(widget);

        function drawSoon() {
            if (!frame) frame = requestAnimationFrame(draw);
        }
        function select(i, render = drawSoon) {
            index = i;
            slider.value = String(i);
            const [time, az, el, km] = samples[i];
            const reading = time + (en ? "　Az " : "　方位 ") + (az % 360).toFixed(1)
                          + (en ? "°　El " : "°　仰角 ") + el.toFixed(1)
                          + (en ? "°　Range " : "°　斜距 ") + km.toFixed(0) + " km";
            find("output").textContent = reading;
            slider.setAttribute("aria-valuetext", reading);
            buttons.forEach((b, j) => b.setAttribute("aria-pressed", String(stops[j] === i)));
            render();
        }
        function pause() {
            clearTimeout(timer);
            timer = null;
            play.textContent = en ? "Play" : "播放";
        }
        function advance() {
            if (index >= last || !widget.isConnected || !canvas.clientWidth) return pause();
            const delay = (samples[index + 1][4] - samples[index][4]) * 1000 / 30;
            timer = setTimeout(() => { select(index + 1); advance(); }, delay);
        }
        play.onclick = () => {
            if (timer) return pause();
            if (fresh || index === last) select(0);
            fresh = false;
            play.textContent = en ? "Pause" : "暂停";
            advance();
        };
        slider.oninput = () => { pause(); fresh = false; select(+slider.value); };

        function draw() {
            frame = null;
            const w = canvas.clientWidth, h = canvas.clientHeight;
            if (w <= 78 || h <= 75) return;
            const dpr = Math.min(devicePixelRatio, 2);
            canvas.width = Math.round(w * dpr);
            canvas.height = Math.round(h * dpr);
            ctx.scale(dpr, dpr);
            const sin = Math.sin(pitch * rad), cos = Math.cos(pitch * rad);
            const ca = Math.cos(yaw), sa = Math.sin(yaw);
            // Orthographic camera fitted to the whole visible hemisphere.
            const r = Math.min((w - 78) / 2, (h - 75) / (1 + sin));
            const cx = w / 2, cy = (h - 18 + r * (1 - sin)) / 2;
            function project([east, north, up]) {
                const right = east * ca + north * sa;
                const away = north * ca - east * sa;
                return [cx + right * r, cy - r * (away * sin + up * cos)];
            }
            function line(points, color, width = 1, dash = []) {
                ctx.beginPath();
                points.forEach(([x,y], i) => i ? ctx.lineTo(x,y) : ctx.moveTo(x,y));
                ctx.strokeStyle = color;
                ctx.lineWidth = width;
                ctx.setLineDash(dash);
                ctx.stroke();
            }
            function dot([x,y], radius, color) {
                ctx.beginPath();
                ctx.arc(x, y, radius, 0, 2 * Math.PI);
                ctx.fillStyle = color;
                ctx.fill();
            }
            const origin = [cx, cy];
            const disk = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
            disk.addColorStop(0, "#123b5b8c");
            disk.addColorStop(1, "#0c2438a6");
            ctx.beginPath();
            ctx.ellipse(cx, cy, r, r * sin, 0, 0, 2 * Math.PI);
            ctx.fillStyle = disk;
            ctx.fill();
            for (const fraction of [0.25, 0.5, 0.75, 1]) {
                line(Array.from({length:121}, (_,i) => project(enu(i*3, 0, fraction))),
                     fraction === 1 ? "#739fc9a6" : "#79b9e436");
            }
            for (let a = 0; a < 360; a += 15) {
                line([project(enu(a, 0, a % 45 ? .96 : 0)), project(enu(a, 0))],
                     a % 90 ? "#79b9e446" : "#a5d6f494");
            }
            const zenith = project([0,0,1]);
            line([origin, zenith], "#afd4ef88", 1, [4,4]);

            const points = positions.map(project), current = points[index];
            const ground = positions.map(([e,n]) => project([e,n,0]));
            line(ground, "#b9d8f57d", 1.2, [3,5]);
            line([current, ground[index]], "#d7ecff99", 1, [3,4]);
            line([origin, current], accent, 1.15, [5,4]);
            ctx.lineJoin = "round";
            ctx.shadowColor = accent;
            ctx.shadowBlur = 8;
            line(points, accent, 2.8);
            ctx.shadowBlur = 0;
            // Direction arrow on the sampled pass.
            const arrow = Math.floor(last * .7), tip = points[arrow];
            const before = points[Math.max(0,arrow-2)];
            const angle = Math.atan2(tip[1]-before[1],tip[0]-before[0]);
            const wing = a => [tip[0]-9*Math.cos(a),tip[1]-9*Math.sin(a)];
            line([wing(angle-.52),tip,wing(angle+.52)], "#f2fcff", 2);
            dot(origin, 3.5, "#d9ecff");
            for (const i of stops) {
                dot(points[i], 5, "#071525");
                dot(points[i], 3, accent);
            }
            dot(current, 10, accent + "42");
            dot(current, 5, "#ffffff");

            // Keep the labels clear of each other, including a peak at either endpoint.
            ctx.font = "600 12px system-ui, sans-serif";
            ctx.textBaseline = "middle";
            ctx.textAlign = "center";
            const boxes = [];
            function label(text, point, color, offsets) {
                const width = ctx.measureText(text).width + 12;
                for (const [dx,dy] of offsets) {
                    const x = clamp(point[0]+dx,width/2+2,w-width/2-2);
                    const y = clamp(point[1]+dy,12,h-32);
                    if (boxes.some(b => Math.abs(x-b.x) < (width+b.width)/2+2 && Math.abs(y-b.y) < 21)) continue;
                    if ([...stops,index].some(i => Math.abs(x-points[i][0]) < width/2+3 && Math.abs(y-points[i][1]) < 13)) continue;
                    boxes.push({x,y,width});
                    if (Math.hypot(dx,dy)>23) line([point,[x,y]], "#8cabc177");
                    ctx.fillStyle = "#061729ed";
                    ctx.beginPath();
                    ctx.roundRect(x-width/2,y-10,width,20,5);
                    ctx.fill();
                    ctx.fillStyle = color;
                    ctx.fillText(text,x,y);
                    return;
                }
            }
            const markers = new Map();
            stops.forEach((i,j) => markers.set(i, (markers.has(i) ? markers.get(i)+" · " : "") + stopNames[j]));
            for (const [i,text] of markers) {
                const side = points[i][0] < cx ? -1 : 1;
                label(text,points[i],accent,[[0,-21],[side*36,-13],[0,21],[-side*36,-14],[0,-43],[0,43]]);
            }
            for (const [i, text] of compass.entries()) {
                const p = project(enu(90-i*90,0));
                const a = Math.atan2(p[1]-cy,p[0]-cx);
                label(text,p,"#c0ddf5",[[17*Math.cos(a),17*Math.sin(a)],[0,18],[0,-18],[26,0],[-26,0]]);
            }
            if (pitch < 78) label(en ? "Zenith" : "天顶",zenith,"#bad5ec",[[0,-15],[30,0],[-30,0]]);
            label(en ? "Observer" : "观测点",origin,"#bad5ec",[[0,17],[0,-17],[34,0],[-34,0]]);
        }

        find(".sky-top").onclick = () => { yaw = 0; pitch = 90; drawSoon(); };
        find(".sky-reset").onclick = canvas.ondblclick = () => { yaw = yaw0; pitch = 25; drawSoon(); };
        canvas.onpointerdown = e => {
            if (!e.isPrimary || e.button !== 0) return;
            canvas.setPointerCapture(e.pointerId);
            drag = {x:e.clientX, y:e.clientY, yaw, pitch};
        };
        canvas.onpointermove = e => {
            if (!drag || !e.isPrimary) return;
            yaw = drag.yaw + (e.clientX - drag.x) * .009;
            pitch = clamp(drag.pitch + (e.clientY - drag.y) * .35, 8, 90);
            drawSoon();
        };
        canvas.onlostpointercapture = () => { drag = null; };
        canvas.onkeydown = e => {
            const shift = {ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowDown:[0,-1],ArrowUp:[0,1]}[e.key];
            if (!shift) return;
            e.preventDefault();
            yaw += shift[0] * 10 * rad;
            pitch = clamp(pitch + shift[1] * 5, 8, 90);
            drawSoon();
        };
        const resize = new ResizeObserver(drawSoon);
        resize.observe(canvas);
        select(peak, draw);
    }

    function showPath(entry) {
        const root = entry.querySelector(".sky-pass");
        if (root && !root.querySelector(".sky-widget")) mount(root);
    }
    // Watch the native open attribute, including keyboard and programmatic changes.
    window.satellitePathObserver?.disconnect();
    window.satellitePathObserver = new MutationObserver(changes => {
        for (const {target} of changes) {
            if (target.matches("details.obs-entry[open]")) showPath(target);
        }
    });
    window.satellitePathObserver.observe(document.body, {
        subtree: true, attributes: true, attributeFilter: ["open"]
    });
    document.querySelectorAll("details.obs-entry[open]").forEach(showPath);
})();
