const canvas = document.getElementById("gameCanvas");
const ctx = canvas.getContext("2d");

let ws = null;
let myId = null;
let gameState = null;
let currentAngle = 0;
let isBoosting = false;

function resize() {
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
}
window.addEventListener("resize", resize);
resize();

function isPhoneLandscape() {
    const isTouchPhone =
        /android|iphone|ipad|ipod|mobile/i.test(navigator.userAgent) ||
        window.matchMedia("(pointer: coarse)").matches;
    const isLandscape = canvas.width > canvas.height;
    return isTouchPhone && isLandscape;
}window.addEventListener("mousemove", (e) => {
    if (!ws) return;
    const dx = e.clientX - canvas.width / 2;
    const dy = e.clientY - canvas.height / 2;
    currentAngle = Math.atan2(dy, dx);
    sendInput();
});

window.addEventListener("keydown", (e) => {
    if (e.code === "Space" && !isBoosting) {
        isBoosting = true;
        sendInput();
    }
});

window.addEventListener("keyup", (e) => {
    if (e.code === "Space") {
        isBoosting = false;
        sendInput();
    }
});

const joystickZone = document.getElementById("joystickZone");
const boostBtn = document.getElementById("boostBtn");
let joyTouchId = null;
let joyCenter = { x: 0, y: 0 };

joystickZone.addEventListener("touchstart", (e) => {
    e.preventDefault();
    const touch = e.changedTouches[0];
    joyTouchId = touch.identifier;
    joyCenter = { x: touch.clientX, y: touch.clientY };
}, { passive: false });

joystickZone.addEventListener("touchmove", (e) => {
    e.preventDefault();
    for (let i = 0; i < e.changedTouches.length; i++) {
        const touch = e.changedTouches[i];
        if (touch.identifier === joyTouchId) {
            const dx = touch.clientX - joyCenter.x;
            const dy = touch.clientY - joyCenter.y;
            if (Math.hypot(dx, dy) > 5) {
                currentAngle = Math.atan2(dy, dx);
                sendInput();
            }
        }
    }
}, { passive: false });

joystickZone.addEventListener("touchend", (e) => {
    for (let i = 0; i < e.changedTouches.length; i++) {
        if (e.changedTouches[i].identifier === joyTouchId) {
            joyTouchId = null;
        }
    }
});

boostBtn.addEventListener("touchstart", (e) => {
    e.preventDefault();
    isBoosting = true;
    sendInput();
}, { passive: false });

boostBtn.addEventListener("touchend", (e) => {
    e.preventDefault();
    isBoosting = false;
    sendInput();
}, { passive: false });

function sendInput() {
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ angle: currentAngle, boost: isBoosting }));
    }
}
function drawSnakeHeadWithEyes(x, y, angle, color) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(angle || 0);

    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(0, 0, 16, 0, Math.PI * 2);
    ctx.fill();

    ctx.strokeStyle = "rgba(0, 0, 0, 0.45)";
    ctx.lineWidth = 2;
    ctx.stroke();

    const eyeOffsets = [-7, 7];
    for (const oy of eyeOffsets) {
        ctx.fillStyle = "#ffffff";
        ctx.beginPath();
        ctx.arc(6.5, oy, 5.2, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = "#111827";
        ctx.lineWidth = 1.4;
        ctx.stroke();

        ctx.fillStyle = "#090d16";
        ctx.beginPath();
        ctx.arc(8.5, oy, 2.6, 0, Math.PI * 2);
        ctx.fill();

        ctx.fillStyle = "#ffffff";
        ctx.beginPath();
        ctx.arc(9.3, oy - 0.9, 0.9, 0, Math.PI * 2);
        ctx.fill();
    }

    ctx.restore();
}
function render() {
    const tile = 90;
    ctx.fillStyle = "#111622";
    ctx.fillRect(0, 0, canvas.width, canvas.height);

    if (gameState && gameState.players[myId]) {
        const me = gameState.players[myId];
        const zoom = isPhoneLandscape()
            ? Math.max(0.42, 0.55 - Math.min(0.13, (me.earned || 0) * 0.012))
            : 1;

        const viewW = canvas.width / zoom;
        const viewH = canvas.height / zoom;
        const camX = me.x - viewW / 2;
        const camY = me.y - viewH / 2;

        ctx.save();
        ctx.scale(zoom, zoom);

        ctx.fillStyle = "#192133";
        const startX = Math.floor(camX / tile) * tile;
        const startY = Math.floor(camY / tile) * tile;
        for (let x = startX; x < camX + viewW + tile; x += tile) {
            for (let y = startY; y < camY + viewH + tile; y += tile) {
                const ix = Math.floor(x / tile);
                const iy = Math.floor(y / tile);
                if ((ix + iy) % 2 === 0) {
                    ctx.fillRect(x - camX, y - camY, tile, tile);
                }
            }
        }

        ctx.translate(-camX, -camY);

        ctx.beginPath();
        ctx.arc(0, 0, 2500, 0, Math.PI * 2);
        ctx.strokeStyle = "#ff3b3b";
        ctx.lineWidth = 15;
        ctx.stroke();

        ctx.fillStyle = "#ffd700";
        for (const orb of gameState.orbs) {
            ctx.beginPath();
            ctx.arc(orb.x, orb.y, 6, 0, Math.PI * 2);
            ctx.fill();
        }

        for (const [, p] of Object.entries(gameState.players)) {
            ctx.fillStyle = p.color;
            for (let i = p.body.length - 1; i >= 1; i--) {
                ctx.beginPath();
                ctx.arc(p.body[i].x, p.body[i].y, 14, 0, Math.PI * 2);
                ctx.fill();
            }
            const headAngle = typeof p.angle === "number"
                ? p.angle
                : (p.body.length > 1 ? Math.atan2(p.y - p.body[1].y, p.x - p.body[1].x) : 0);
            drawSnakeHeadWithEyes(p.x, p.y, headAngle, p.color);

            ctx.fillStyle = "#ffffff";
            ctx.font = "bold 16px Arial";
            ctx.textAlign = "center";
            ctx.fillText(`${p.name} ($${p.earned.toFixed(2)})`, p.x, p.y - 26);
        }
        ctx.restore();

        if (gameState.top1) {
            const angleToTop1 = Math.atan2(gameState.top1.y - me.y, gameState.top1.x - me.x);
            const margin = 50;
            const indicatorX = canvas.width / 2 + Math.cos(angleToTop1) * (canvas.width / 2 - margin);
            const indicatorY = canvas.height / 2 + Math.sin(angleToTop1) * (canvas.height / 2 - margin);

            ctx.font = "28px Arial";
            ctx.textAlign = "center";
            ctx.fillText("👑", indicatorX, indicatorY);
        }
    }
    requestAnimationFrame(render);
}
requestAnimationFrame(render);
