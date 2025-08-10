console.log("Functions loaded");
function toggleClass(id) {
    // first toggle the existing highlighted class
    const highlightedTasks = document.querySelectorAll(".task-row.highlighted");
    highlightedTasks.forEach(task => {
        task.classList.remove("highlighted");
    });
    console.log("Toggling class for:", id);
    const task_div = document.querySelector(id);
    task_div.classList.toggle("temp-highlight");
}