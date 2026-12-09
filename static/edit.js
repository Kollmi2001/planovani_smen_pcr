const dialog = document.querySelector("#shift-dialog");
const form = dialog.querySelector("form");
const field = name => form.elements.namedItem(name);

function updateMode() {
    const singlePatrol = field("mode").value !== "normal";
    document.querySelector("#second-patrol").hidden = singlePatrol;
    field("p2").disabled = singlePatrol;
}

document.querySelectorAll("button[data-shift]").forEach(button => {
    button.addEventListener("click", () => {
        const shift = JSON.parse(button.dataset.shift);
        for (const name of ["day", "kind", "mode", "p1", "p2"]) {
            field(name).value = shift[name] ?? "";
        }
        field("locked").checked = Boolean(shift.locked);
        const date = shift.day.split("-").reverse().join(".");
        const hours = shift.kind === "D" ? "07:00–19:00" : "19:00–07:00 (+1 den)";
        document.querySelector("#shift-when").textContent = date + " · " + hours;
        updateMode();
        dialog.showModal();
    });
});

field("mode").addEventListener("change", updateMode);
document.querySelector("#cancel-edit").addEventListener("click", () => dialog.close());

document.querySelectorAll("form[data-delete-patrol]").forEach(deleteForm => {
    deleteForm.addEventListener("submit", event => {
        if (!window.confirm("Trvale smazat účet hlídkaře " + deleteForm.dataset.deletePatrol + "?")) {
            event.preventDefault();
        }
    });
});
