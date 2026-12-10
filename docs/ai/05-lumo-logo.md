# Логотип Lumo

Исходный логотип Lumo — стеклянная плитка с облачком, оранжевым сообщением и орбитой, ниже слово Lumo. Исходник сохранён в `companion/static/lumo-brand.png`. Через image_gen подготовлена отдельная иконка с прозрачным внешним фоном. Финальный файл — `companion/static/lumo-icon.png`; название набрано системным шрифтом рядом с ним.

Это производный вариант с генеративной обработкой, не точная пиксельная обрезка. После очистки край дополнительно ограничен скруглённым контейнером CSS. Файлы не требуют image_gen при запуске сайта.

## Первый промпт

Вход: предоставленный пользователем логотип. `transparent_background=true`.

> Use case: background-extraction. Edit target: the attached Lumo logo. Extract ONLY the upper square rounded glass app icon, containing the smiling white cloud with thick black outlines holding an orange chat bubble and the orange orbital swoosh and sparkle. Completely remove the outside white page backdrop and remove the separate Lumo wordmark below the icon. Keep the artwork inside the rounded-square icon, colors, character and proportions as close to the provided original as possible. Output one tightly cropped SQUARE icon, with just 3 percent transparent padding. True transparent background OUTSIDE the rounded glass tile (alpha); no white rectangle or checkerboard, no text. Preserve the glossy orange and clear glass style, white cloud, thick black outlines and orange orbit. This is a crop/cutout, not a logo redesign.

## Очистка края

Вход: результат первого вызова. `transparent_background=true`.

> Precise cleanup of this Lumo icon cutout. Keep the cloud, orange speech bubble, orbit, glass tile and all interior artwork unchanged. Remove EVERY stray pixel, white fringe, colored speck, glow and noise OUTSIDE the smooth rounded-square tile silhouette. The exterior must be perfectly clean fully transparent alpha. No shadow outside the silhouette. Make the crop tight and square, with 4 percent clean transparent margin. Do not redesign, add text, or add any decorative elements. Smooth antialiased rounded rectangle outer edge, no rough edge.

Другой пользовательский референс — глянцевые оранжевые кнопки отправки — использован как визуальный ориентир для CSS-градиентов, бликов, формы поля ввода и состояний кнопки. Он не включён в сайт как фоновое изображение.
