import { FormExtensionAbility, formBindingData } from '@kit.FormKit';
import { Want } from '@kit.AbilityKit';
import { DesktopStore } from './DesktopStore';

export default class TelemetryWidget extends FormExtensionAbility {
  onAddForm(want: Want): formBindingData.FormBindingData {
    const store = new DesktopStore(this.context);
    const id = want.parameters ? want.parameters['ohos.extra.param.key.form_identity'] : '';
    return formBindingData.createFormBindingData(store.snapshot(id ? String(id) : ''));
  }

  onUpdateForm(formId: string): void {
    new DesktopStore(this.context).update(formId);
  }

  onFormEvent(formId: string, message: string): void {
    const store = new DesktopStore(this.context);
    try {
      const action = JSON.parse(message) as Record<string, string>;
      if (action.mode === 'next') {
        store.next(formId);
        return;
      }
    } catch (error) {
      console.warn('OHCG: invalid desktop action');
    }
    store.update(formId);
  }

  onCastToNormalForm(formId: string): void { new DesktopStore(this.context).update(formId); }
  onRemoveForm(formId: string): void { new DesktopStore(this.context).remove(formId); }
}
