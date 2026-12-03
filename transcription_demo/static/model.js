const intentModelSelect = document.querySelector('#intent-model');
let intentModelLocks = 0;

window.intentModelSelection = {
  value() {
    return intentModelSelect.value;
  },
  lock() {
    intentModelLocks++;
    intentModelSelect.disabled = true;
  },
  unlock() {
    intentModelLocks = Math.max(0, intentModelLocks - 1);
    intentModelSelect.disabled = intentModelLocks > 0;
  },
};
