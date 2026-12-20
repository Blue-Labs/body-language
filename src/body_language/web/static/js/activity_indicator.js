// requestAnimationFrame-driven Undulating Horizontal Tri-Dot Activity Controller
export class TriDotActivityController {
  constructor(containerSelector = "#global-tri-dot") {
    this.container = document.querySelector(containerSelector);
    this.dots = this.container ? Array.from(this.container.querySelectorAll(".dot")) : [];
    this.activeCount = 0;
    this.rafId = null;
  }

  beginActivity() {
    this.activeCount += 1;
    if (this.container && this.container.hidden) {
      this.container.hidden = false;
      this.startLoop();
    }
  }

  endActivity() {
    this.activeCount = Math.max(0, this.activeCount - 1);
    if (this.activeCount === 0 && this.container) {
      this.container.hidden = true;
      if (this.rafId !== null) {
        cancelAnimationFrame(this.rafId);
        this.rafId = null;
      }
    }
  }

  startLoop() {
    const animate = (timestamp) => {
      if (this.activeCount <= 0) return;
      const t = timestamp * 0.006;
      this.dots.forEach((dot, idx) => {
        const phase = t - idx * 0.85;
        const yOffset = Math.sin(phase) * 4.0;
        const scale = 0.85 + (Math.sin(phase) + 1) * 0.22;
        const opacity = 0.45 + (Math.sin(phase) + 1) * 0.27;
        dot.style.transform = `translate3d(0, ${yOffset.toFixed(2)}px, 0) scale(${scale.toFixed(2)})`;
        dot.style.opacity = opacity.toFixed(2);
      });
      this.rafId = requestAnimationFrame(animate);
    };
    this.rafId = requestAnimationFrame(animate);
  }

  async wrap(promiseFactory) {
    this.beginActivity();
    try {
      return await promiseFactory();
    } finally {
      this.endActivity();
    }
  }
}
