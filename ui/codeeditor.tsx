import React, { useEffect, useRef } from "react";
import { basicSetup } from "codemirror";
import { EditorView } from "@codemirror/view";

export function CodeEditor({ initial, change }: { initial: string; change: (text: string) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const editor = new EditorView({
      parent: ref.current!,
      doc: initial,
      extensions: [
        basicSetup,
        EditorView.lineWrapping,
        EditorView.updateListener.of((view) => {
          if (view.docChanged) change(view.state.doc.toString());
        }),
      ],
    });
    return () => editor.destroy();
  }, []);
  return <div ref={ref} className="codebox" />;
}
