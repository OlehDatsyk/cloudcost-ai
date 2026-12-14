import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ChartFrame, ShareBar } from "@/components/charts";
import { ImportStatusBadge, Money, SeverityBadge, SourceLabel } from "@/components/common";

describe("components", () => {
  it("shows rounded money with the exact value as a tooltip", () => {
    render(<Money value="12.3456789" currency="USD" />);
    const el = screen.getByText(/12\.35/);
    expect(el).toHaveAttribute("title", "12.3456789 USD");
  });
  it("labels AI and rule-based output differently", () => {
    render(
      <>
        <SourceLabel source="ai" provider="anthropic" />
        <SourceLabel source="rules" />
      </>,
    );
    expect(screen.getByText(/AI-generated/)).toBeInTheDocument();
    expect(screen.getByText(/Rule-based/)).toBeInTheDocument();
  });
  it("shows import and severity states", () => {
    render(
      <>
        <ImportStatusBadge status="completed_with_errors" />
        <SeverityBadge severity="high" />
      </>,
    );
    expect(screen.getByText("Completed with errors")).toBeInTheDocument();
    expect(screen.getByText("high")).toBeInTheDocument();
  });
  it("every chart has a table view", async () => {
    render(<ChartFrame chart={<div>the chart</div>} table={<div>the table</div>} label="Test chart" />);
    expect(screen.getByRole("img", { name: "Test chart" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Table/ }));
    expect(screen.getByText("the table")).toBeInTheDocument();
  });
  it("clamps share bars", () => {
    const { container } = render(<ShareBar value={250} />);
    expect((container.querySelector("[style]") as HTMLElement).style.width).toBe("100%");
  });
});
