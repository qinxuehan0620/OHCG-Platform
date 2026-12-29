import { FormExtensionAbility, formBindingData, formProvider } from '@kit.FormKit';
import { Want } from '@kit.AbilityKit';

export default class TelemetryWidget extends FormExtensionAbility {
  onAddForm(want: Want): formBindingData.FormBindingData {
    return formBindingData.createFormBindingData({ alarm: false });
  }

  onUpdateForm(formId: string): void {
    this.showSample(formId, false);
  }

  onFormEvent(formId: string, message: string): void {
    try {
      const params = JSON.parse(message) as Record<string, string>;
      if (params.mode === 'alarm' || params.mode === 'normal') {
        this.showSample(formId, params.mode === 'alarm');
      }
    } catch (error) {
      console.warn('OHCG: invalid form event');
    }
  }

  private showSample(formId: string, alarm: boolean): void {
    const data = formBindingData.createFormBindingData({ alarm: alarm });
    formProvider.updateForm(formId, data).catch((error: Error) => {
      console.error('OHCG: form update failed: ' + error.message);
    });
  }
}
