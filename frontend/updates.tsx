import * as React from 'react';
import { Button, Icon, Modal, Notice } from './core.js';

type Progress = { received: number; total: number | null };
type Available = { version: string };
type Status = 'idle' | 'checking' | 'current' | 'available' | 'unavailable';
type Dialog = 'closed' | 'confirm' | 'installing' | 'error';
const checkInterval = 6 * 60 * 60 * 1000;

export function useDesktopUpdates(testEdition: boolean, canClose: boolean) {
  // The host only enables the updater in an interactive Windows installation.
  const host = testEdition && window.__CANAMO_UPDATES__ === true ? window.__TAURI__ : undefined;
  const [status, setStatus] = React.useState<Status>('idle');
  const [version, setVersion] = React.useState('');
  const [later, setLater] = React.useState('');
  const [dialog, setDialog] = React.useState<Dialog>('closed');
  const [progress, setProgress] = React.useState<Progress>({ received: 0, total: null });
  const [failure, setFailure] = React.useState('');
  const checking = React.useRef(false);
  const installing = React.useRef(false);
  const open = dialog !== 'closed';

  const check = React.useCallback(async () => {
    if (!host || checking.current || installing.current || open) return;
    checking.current = true;
    setStatus('checking');
    try {
      const result = await host.core.invoke<Available | null>('check_for_update');
      setVersion(result?.version ?? '');
      setStatus(result ? 'available' : 'current');
    } catch {
      // A failed background check must not interrupt work or claim we're up to date.
      setStatus('unavailable');
    } finally {
      checking.current = false;
    }
  }, [host, open]);

  React.useEffect(() => {
    if (!host || open) return;
    const first = window.setTimeout(check, 1500);
    const interval = window.setInterval(check, checkInterval);
    return () => {
      window.clearTimeout(first);
      window.clearInterval(interval);
    };
  }, [check, host, open]);

  React.useEffect(() => {
    if (!open) return;
    const blockShortcuts = (event: KeyboardEvent) => {
      if (
        event.key === 'F2' ||
        event.key === 'F3' ||
        ((event.ctrlKey || event.metaKey) && ['k', 'r', 'w'].includes(event.key.toLowerCase())) ||
        event.key === 'F5'
      ) {
        event.preventDefault();
        event.stopPropagation();
      }
    };
    window.addEventListener('keydown', blockShortcuts, true);
    return () => window.removeEventListener('keydown', blockShortcuts, true);
  }, [open]);

  async function install() {
    if (!host || !canClose || !version || installing.current || checking.current) return;
    installing.current = true;
    setDialog('installing');
    setProgress({ received: 0, total: null });
    let stop: (() => void) | undefined;
    try {
      stop = await host.event?.listen<Progress>('update-progress', ({ payload }) => {
        if (installing.current) setProgress(payload);
      });
      // Rust rechecks the exact version, verifies the signature and creates a backup.
      // Windows closes the app on handoff. Keep the screen locked on success.
      await host.core.invoke('install_update', { version });
    } catch (reason) {
      installing.current = false;
      setFailure(
        typeof reason === 'string' && reason
          ? reason
          : 'No se ha podido completar la actualización. Comprueba la conexión y el espacio disponible.',
      );
      setDialog('error');
    } finally {
      stop?.();
    }
  }
  return {
    enabled: Boolean(host),
    version,
    status,
    check,
    open,
    dialog,
    progress,
    failure,
    install,
    showBanner: Boolean(host && canClose && version && version !== later && status === 'available'),
    defer: () => setLater(version),
    offer: () => {
      if (host && canClose && version && !checking.current) setDialog('confirm');
    },
    close: () => {
      if (!installing.current) setDialog('closed');
    },
  };
}

type Updates = ReturnType<typeof useDesktopUpdates>;

export function UpdateBanner({ updates }: { updates: Updates }) {
  if (!updates.showBanner) return null;
  return (
    <section className="update-banner" aria-label="Actualización disponible">
      <Icon name="download" />
      <div role="status">
        <strong>Hay una nueva versión disponible</strong>
        <span>Versión {updates.version} · También puedes instalarla desde Configuración.</span>
      </div>
      <div className="actions">
        <Button tone="primary" onClick={updates.offer}>
          Actualizar ahora
        </Button>
        <Button onClick={updates.defer}>Más tarde</Button>
      </div>
    </section>
  );
}

export function UpdateSettings({ updates, busy }: { updates: Updates; busy: boolean }) {
  if (!updates.enabled) return null;
  const messages = {
    idle: 'Se buscan nuevas versiones al abrir el programa y cada seis horas.',
    checking: 'Buscando actualizaciones…',
    current: 'Tienes la versión más reciente.',
    unavailable:
      'No se pudo comprobar la versión. Puedes seguir trabajando y volver a intentarlo después.',
    available: 'Ya puedes instalar la versión ' + updates.version + '.',
  };
  return (
    <section className="update-settings" aria-label="Actualizaciones">
      <h3>Actualizaciones</h3>
      <p role="status">{messages[updates.status]}</p>
      <div className="actions">
        {updates.status === 'available' && (
          <Button tone="primary" icon="download" disabled={busy} onClick={updates.offer}>
            Actualizar ahora
          </Button>
        )}
        <Button busy={updates.status === 'checking'} disabled={busy} onClick={updates.check}>
          Buscar actualizaciones
        </Button>
      </div>
    </section>
  );
}

export function UpdateDialog({ updates }: { updates: Updates }) {
  if (!updates.open) return null;
  const { received, total } = updates.progress;
  const percent =
    total && total > 0 ? Math.min(100, Math.floor((100 * received) / total)) : undefined;
  const busy = updates.dialog === 'installing';
  const failed = updates.dialog === 'error';
  return (
    <Modal
      title={failed ? 'No se ha podido actualizar' : 'Actualizar a la versión ' + updates.version}
      onClose={updates.close}
      locked={busy}
    >
      {busy ? (
        <div className="update-progress">
          <p role="status">
            {percent === 100
              ? 'Verificando la descarga y preparando la instalación…'
              : received > 0
                ? 'Descargando la actualización…'
                : 'Preparando la descarga…'}
          </p>
          <progress aria-label="Descarga de la actualización" max={100} value={percent} />
          <span>
            {percent === undefined
              ? (received / 1048576).toLocaleString('es-ES', { maximumFractionDigits: 1 }) + ' MB'
              : percent + ' %'}
          </span>
          <p>Espera a que el programa se cierre. Mantén el equipo encendido.</p>
        </div>
      ) : (
        <>
          {failed ? (
            <Notice tone="error">{updates.failure}</Notice>
          ) : (
            <p>
              El programa descargará la actualización, comprobará su firma y guardará una copia
              local de tus datos. Después se cerrará para instalarla.
            </p>
          )}
          <div className="form-actions">
            <Button onClick={updates.close}>Volver</Button>
            {!failed && (
              <Button tone="primary" icon="download" onClick={updates.install}>
                Descargar e instalar
              </Button>
            )}
          </div>
        </>
      )}
    </Modal>
  );
}
