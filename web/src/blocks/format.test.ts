import { describe, expect, it } from "vitest";
import { direction, formatNumber, formatPct, formatSigned, formatUsd } from "./format";

describe("format (no rounding, no arithmetic)", () => {
  it("adds thousands separators only", () => {
    expect(formatNumber(668241.53)).toBe("668,241.53");
    expect(formatNumber(6137317.9)).toBe("6,137,317.9");
    expect(formatNumber(-862988.86)).toBe("-862,988.86");
    expect(formatNumber(100)).toBe("100");
    expect(formatNumber(0)).toBe("0");
  });
  it("leaves strings, null and huge numbers as sent", () => {
    expect(formatNumber("2013")).toBe("2013");
    expect(formatNumber(null)).toBe("");
    expect(formatNumber(1e21)).toBe("1e+21");
  });
  it("signs and percents without multiplying", () => {
    expect(formatSigned(862988.86)).toBe("+862,988.86");
    expect(formatPct(16.4)).toBe("+16.4%");
    expect(formatPct(-23.2)).toBe("-23.2%");
    expect(formatPct(0)).toBe("0%");
    expect(formatUsd(0.00025864)).toBe("$0.00025864");
  });
  it("direction", () => {
    expect(direction(1)).toBe("up");
    expect(direction(-1)).toBe("down");
    expect(direction(0)).toBe("flat");
    expect(direction(null)).toBeNull();
  });
});
