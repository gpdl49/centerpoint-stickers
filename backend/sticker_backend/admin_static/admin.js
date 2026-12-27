// Number stickers in the order they are chosen. The form also works without this.
const boxes = [...document.querySelectorAll('input[name="sticker"]')];
const count = document.getElementById("chosen");
const order = (box) => document.getElementsByName(`position-${box.value}`)[0];

function update() {
  count.textContent = `${boxes.filter((box) => box.checked).length} chosen`;
}

if (count) {
  for (const box of boxes) {
    box.addEventListener("change", () => {
      const others = boxes.filter((other) => other.checked && other !== box);
      const last = Math.max(0, ...others.map((other) => Number(order(other).value) || 0));
      order(box).value = box.checked ? last + 1 : "";
      update();
    });
  }
  update();
}
