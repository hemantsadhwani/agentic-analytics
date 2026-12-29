// SVG text does not wrap, and the page uses the computer's own font, which may be wider than the one here.
import { useLayoutEffect, useRef, type SVGProps } from "react";

type Props = SVGProps<SVGTextElement> & { /** the room for the text, in the drawing's own units */ room: number };

/** One line of text in a drawing. A text that is wider than its room is pressed together to fit. */
export function FitText({ room, ...text }: Props) {
  const ref = useRef<SVGTextElement>(null);
  useLayoutEffect(() => {
    const line = ref.current;
    if (!line?.getComputedTextLength) return; // a test without a layout
    line.removeAttribute("textLength"); // measure the text as the font draws it
    if (line.getComputedTextLength() <= room) return;
    line.setAttribute("lengthAdjust", "spacingAndGlyphs");
    line.setAttribute("textLength", String(room));
  });
  return <text ref={ref} {...text} />;
}
