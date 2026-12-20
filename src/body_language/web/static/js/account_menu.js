// Top-right kebab menu for Account, Settings, Security, and Sharing.

export class AccountMenu {
  constructor() {
    this.trigger = document.getElementById("account-menu-trigger");
    this.menu = document.getElementById("account-menu");
  }

  bind() {
    if (!this.trigger || !this.menu) return;
    this.trigger.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      const open = this.menu.hidden;
      this.menu.hidden = !open;
      this.trigger.setAttribute("aria-expanded", open ? "true" : "false");
    });
    this.menu.querySelectorAll("[data-overlay-target]").forEach((item) => {
      item.addEventListener("click", () => this.close());
    });
    document.addEventListener("click", (event) => {
      if (!this.menu.hidden && !this.menu.contains(event.target) && event.target !== this.trigger) {
        this.close();
      }
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") this.close();
    });
  }

  close() {
    if (!this.menu || !this.trigger) return;
    this.menu.hidden = true;
    this.trigger.setAttribute("aria-expanded", "false");
  }
}
