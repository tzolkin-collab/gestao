const query = new URLSearchParams(location.search);
document.getElementById("host").textContent = query.get("host") || "";

for (const button of document.querySelectorAll("[data-choice]")) {
  button.addEventListener("click", () => {
    chrome.runtime.sendMessage({ approval: query.get("id"), choice: button.dataset.choice });
  });
}

let left = 60;
setInterval(() => {
  left = Math.max(0, left - 1);
  document.getElementById("left").textContent = String(left);
}, 1000);
