// Interactive AI Meal Portion Slider & Per-Item Macro Recalculator
export class MealPortionAdjuster {
  constructor(offlineQueue) {
    this.offlineQueue = offlineQueue;
    this.currentMeal = null;
    this.bindEvents();
  }

  bindEvents() {
    const slider = document.getElementById("meal-consumed-slider");
    const ratioLabel = document.getElementById("meal-ratio-label");
    if (slider && ratioLabel) {
      slider.addEventListener("input", (e) => {
        const pct = Number(e.target.value);
        ratioLabel.textContent = `${pct}%`;
        this.recalculateDisplay(pct / 100.0);
      });
    }
  }

  loadMealResult(mealData) {
    this.currentMeal = mealData;
    this.recalculateDisplay(mealData.consumed_ratio ?? 1.0);
  }

  recalculateDisplay(ratio) {
    if (!this.currentMeal) return;
    const activeItems = (this.currentMeal.items || []).filter((i) => i.included !== false);
    const cals = Math.round(activeItems.reduce((acc, i) => acc + i.calories, 0) * ratio);
    const carbs = (activeItems.reduce((acc, i) => acc + i.carbs_g, 0) * ratio).toFixed(1);
    const protein = (activeItems.reduce((acc, i) => acc + i.protein_g, 0) * ratio).toFixed(1);
    const fat = (activeItems.reduce((acc, i) => acc + i.fat_g, 0) * ratio).toFixed(1);

    const readout = document.querySelector('[data-telemetry-id="meal-effective-macros"]');
    if (readout) {
      readout.textContent = `${cals} kcal | Carbs: ${carbs}g | Protein: ${protein}g | Fat: ${fat}g`;
    }
  }
}
