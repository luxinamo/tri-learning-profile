'use strict';

// Animate the actual curves of the original illustration. A dot follows a
// strand, so it remains on the ribbon even as the neighbouring curves move.
window.startProfileMotion = function (host, control) {
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const original = new Image();
  original.alt = '';
  const canvas = document.createElement('canvas');
  const pen = canvas.getContext('2d');
  const tau = 2 * Math.PI;
  let disposed = false, paused = false, visible = true;
  let lines, points, gradient, frame, previous, time = 0;
  const picture = 'assets/map.svg';

  function resize() {
    const width = Math.max(1, Math.round(host.clientWidth * Math.min(2.5, devicePixelRatio)));
    if (!pen || canvas.width === width && gradient) return;
    canvas.width = width;
    canvas.height = Math.round(width * .8);
    pen.setTransform(width / 500, 0, 0, canvas.height / 400, 0, 0);
    gradient = pen.createLinearGradient(96, 324, 388, 65);
    gradient.addColorStop(0, '#69aaff');
    gradient.addColorStop(.55, '#28e6cd');
    gradient.addColorStop(1, '#befbe7');
    if (lines) render();
  }

  function render() {
    const phase = tau * time / 12;
    pen.clearRect(0, 0, 500, 400);
    pen.lineWidth = host.clientWidth < 260 ? 1.1 : .85;
    pen.strokeStyle = gradient;
    pen.globalAlpha = .66;
    for (const {base, xy, depth} of lines) {
      pen.beginPath();
      const shift = phase + depth;
      for (let i = 0; i < xy.length; i += 2) {
        const angle = tau * i / xy.length;
        const wave = 10 * Math.sin(3 * angle - shift) + 6 * Math.cos(2 * angle + phase);
        const twist = 6 * Math.cos(4 * angle + shift) + 3 * Math.sin(phase - depth);
        const x = xy[i] = base[i] + wave * Math.cos(angle) - twist * Math.sin(angle);
        const y = xy[i + 1] = base[i + 1] + wave * Math.sin(angle) + twist * Math.cos(angle);
        pen.lineTo(x, y);
      }
      pen.closePath();
      pen.stroke();
    }
    for (const {line, index} of points) {
      const {xy} = lines[line];
      const n = xy.length / 2;
      const t = (index + time * n / 32) % n;
      const a = Math.floor(t) * 2, b = (a + 2) % xy.length, f = t % 1;
      const x = xy[a] * (1 - f) + xy[b] * f;
      const y = xy[a + 1] * (1 - f) + xy[b + 1] * f;
      pen.globalAlpha = .32;
      pen.fillStyle = '#5aeddc';
      pen.beginPath();
      pen.arc(x, y, 10 + 1.8 * Math.sin(3 * phase + index), 0, tau);
      pen.fill();
      pen.globalAlpha = 1;
      pen.fillStyle = '#d5fffc';
      pen.beginPath();
      pen.arc(x, y, 4.5, 0, tau);
      pen.fill();
    }
  }

  function tick(now) {
    if (!previous || now - previous >= 31) {
      if (previous) time += Math.min(80, now - previous) / 1000;
      previous = now;
      render();
    }
    frame = requestAnimationFrame(tick);
  }
  function sync() {
    cancelAnimationFrame(frame);
    previous = 0;
    if (disposed) return;
    const still = !lines || reduced.matches;
    control.hidden = still;
    if (still) {
      if (!original.src) original.src = picture;
      host.replaceChildren(original);
      return;
    }
    control.setAttribute('aria-label', paused ? '播放动画' : '暂停动画');
    if (host.firstChild !== canvas) host.replaceChildren(canvas);
    if (visible && !document.hidden && !paused) frame = requestAnimationFrame(tick);
  }
  const bounds = new ResizeObserver(resize);
  const view = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; sync(); });
  bounds.observe(host);
  view.observe(host);
  reduced.addEventListener('change', sync);
  document.addEventListener('visibilitychange', sync);
  control.onclick = () => { paused = !paused; sync(); };

  // Defer curve parsing entirely for users who prefer a static illustration.
  function prepare() {
    if (!pen || reduced.matches) return sync();
    reduced.removeEventListener('change', prepare);
    fetch(picture).then(r => r.text()).then(xml => {
      if (disposed) return;
      const svg = new DOMParser().parseFromString(xml, 'image/svg+xml');
      const paths = Array.from(svg.querySelectorAll('path'));
      const tracks = paths.map((path, i) => {
        const base = Float32Array.from(path.getAttribute('d').match(/-?[\d.]+/g), Number);
        return {base, xy: new Float32Array(base.length), depth: 2.6 * i / paths.length};
      });
      points = Array.from(svg.querySelectorAll('circle[r="4.5"]'), dot => {
        const x = Math.fround(Number(dot.getAttribute('cx')));
        const y = Math.fround(Number(dot.getAttribute('cy')));
        for (const [line, {base}] of tracks.entries()) {
          for (let i = 0; i < base.length; i += 2) {
            if (base[i] === x && base[i+1] === y) return {line, index: i / 2};
          }
        }
        throw Error('Missing marker');
      });
      if (!points.length || !tracks.length) throw Error('Empty illustration');
      lines = tracks;
      resize();
      render();
      sync();
    }).catch(() => { lines = null; sync(); });
  }
  if (pen && reduced.matches) reduced.addEventListener('change', prepare);
  prepare();
  return () => {
    disposed = true;
    cancelAnimationFrame(frame);
    bounds.disconnect();
    view.disconnect();
    document.removeEventListener('visibilitychange', sync);
    reduced.removeEventListener('change', sync);
    reduced.removeEventListener('change', prepare);
    control.onclick = null;
  };
};
