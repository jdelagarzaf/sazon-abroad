for (const photo of document.querySelectorAll(".recipe-card-photo")) {
  const recover = () => {
    if (photo.dataset.fallback) {
      photo.src = photo.dataset.fallback;
      delete photo.dataset.fallback;
    } else {
      photo.hidden = true;
    }
  };
  photo.addEventListener("error", recover);
  if (photo.complete && !photo.naturalWidth) recover();
}
