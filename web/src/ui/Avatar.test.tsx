// @vitest-environment jsdom
import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, render } from "@testing-library/react";
import { Avatar } from "./Avatar";

afterEach(cleanup);

it("tries the new portrait after switching away from a failed image", () => {
  const { container, rerender } = render(<Avatar id="missing" name="Missing" />);
  fireEvent.error(container.querySelector("img")!);
  expect(container.textContent).toBe("M");
  rerender(<Avatar id="frieren" name="Frieren" />);
  expect(container.querySelector("img")?.getAttribute("src")).toBe("/assets/frieren.webp");
});
