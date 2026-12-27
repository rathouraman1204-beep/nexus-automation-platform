import { useStudio } from "./store";

const definition = {
  schema: "nexus.workflow" as const,
  schemaVersion: 1 as const,
  name: "Demo",
  nodes: [{ id: "t", type: "trigger.manual", name: "Manual", position: { x: 0, y: 0 }, parameters: {} }],
  connections: [],
  settings: {},
};

test("undo restores the previous workflow definition", () => {
  useStudio.getState().setDefinition(definition, false);
  useStudio.getState().setDefinition({ ...definition, name: "Changed" });
  expect(useStudio.getState().definition?.name).toBe("Changed");
  useStudio.getState().undo();
  expect(useStudio.getState().definition?.name).toBe("Demo");
});
