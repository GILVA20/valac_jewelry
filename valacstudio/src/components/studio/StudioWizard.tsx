import { useState, useCallback } from "react";
import { initialStudioState, type StudioState } from "@/lib/studio-types";
import { StepIndicator } from "./StepIndicator";
import { StepConfiguracion } from "./StepConfiguracion";
import { StepUpload } from "./StepUpload";
import { StepStage1 } from "./StepStage1";
import { StepSelectBase } from "./StepSelectBase";
import { StepStage2 } from "./StepStage2";
import { StepResultado } from "./StepResultado";
import { Button } from "@/components/ui/button";
import { ArrowLeft } from "lucide-react";

const STEP_LABELS = [
  "Configuración",
  "Subir fotos",
  "Generando",
  "Imagen base",
  "Montando",
  "Resultado",
];

export function StudioWizard() {
  const [state, setState] = useState<StudioState>(initialStudioState);

  const update = useCallback(
    (partial: Partial<StudioState>) =>
      setState((prev) => ({ ...prev, ...partial })),
    []
  );

  const goBack = () => {
    if (state.step > 1) update({ step: state.step - 1 });
  };

  return (
    <div className="min-h-screen bg-background">
      <header className="border-b border-border">
        <div className="bg-[#171614] px-4 py-2 text-[#e8d4a0]">
          <div className="mx-auto flex max-w-5xl justify-between text-[10px] font-medium tracking-[0.14em]">
            <span>VALAC JOYAS</span>
            <span>PANEL DE ADMINISTRACIÓN</span>
          </div>
        </div>
        <div className="bg-white px-4">
          <div className="mx-auto flex min-h-20 max-w-5xl items-center gap-4">
            <a
              href="/admin/"
              className="font-display text-2xl font-semibold tracking-tight text-foreground no-underline hover:text-primary"
            >
              VALAC Joyas
              <span className="mt-1 block font-sans text-[9px] font-semibold tracking-[0.22em] text-muted-foreground">
                ADMINISTRACIÓN
              </span>
            </a>
            <div className="ml-auto flex items-center gap-4 sm:gap-6">
              <div className="text-right">
                <h1 className="font-display text-base font-semibold text-foreground sm:text-lg">
                  VALAC Studio
                </h1>
                <span className="text-xs text-muted-foreground">Beta</span>
              </div>
              <a
                href="/admin/"
                className="rounded-sm text-xs font-medium text-muted-foreground hover:text-foreground hover:underline decoration-primary decoration-2 underline-offset-4 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary sm:text-sm"
              >
                Volver al panel
              </a>
            </div>
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-3xl px-4 py-6">
        {/* Step indicator */}
        <StepIndicator current={state.step} labels={STEP_LABELS} />

        {/* Back button */}
        {state.step > 1 && (
          <Button
            variant="ghost"
            size="sm"
            onClick={goBack}
            className="mb-4 -ml-2 text-muted-foreground"
          >
            <ArrowLeft className="mr-1 h-4 w-4" />
            Volver
          </Button>
        )}

        {/* Steps */}
        <div className="studio-step-enter" key={state.step}>
          {state.step === 1 && <StepConfiguracion state={state} update={update} />}
          {state.step === 2 && <StepUpload state={state} update={update} />}
          {state.step === 3 && <StepStage1 state={state} update={update} />}
          {state.step === 4 && <StepSelectBase state={state} update={update} />}
          {state.step === 5 && <StepStage2 state={state} update={update} />}
          {state.step === 6 && <StepResultado state={state} update={update} />}
        </div>
      </div>
    </div>
  );
}
