# Preguntas Frecuentes (FAQ)

## Preguntas frecuentes sobre Sentinel Guard

Este documento reune las preguntas frecuentes (FAQ) mas comunes sobre el uso y funcionamiento del sistema de alarma Sentinel Guard. Incluye dudas generales sobre dispositivos, conectividad, bateria, alcance LoRa, multiples usuarios y cobertura sin internet. Para dudas especificas sobre instalacion o solucion de problemas, consulta los documentos dedicados.

## Que es Senti y como se configura

Senti es el asistente de Sentinel Guard. Vive dentro de la app: es el boton flotante que aparece en todas las
pantallas. Le puedes escribir dudas sobre tu alarma ("como agrego un sensor?", "que hace la bengala en modo
pregunta?") y tambien darle ordenes en tus palabras ("arma la alarma", "esta armada la casa?", "desarma la
bodega"). Antes de desarmar te pregunta con dos botones y te dice que equipo va a desarmar.

Senti no necesita configuracion: viene incluido en la app y funciona en cuanto inicias sesion. Solo necesitas:
- Tener la app Sentinel Guard instalada y haber iniciado sesion con tu cuenta.
- Tener tus equipos dados de alta en esa cuenta (o compartidos contigo por la familia): Senti solo arma y desarma
  los equipos que ves en la app.
- Conexion a internet en el telefono.

Si no ves el boton de Senti, revisa en Perfil > Notificaciones > Senti que este encendido: desde ahi se muestra u
oculta el asistente. Si quieres usar frases en lugar de comandos en Telegram, el bot tambien las entiende, sin
configurar nada.

Si te preguntas como configuro a Senti, como activo a Senti, como enciendo el asistente, como pongo el chat del
asistente o como ajusto a Senti: no hay nada que configurar. Senti queda listo al iniciar sesion en la app y, si lo
ocultaste, se vuelve a encender en Perfil > Notificaciones > Senti.

## Para que sirve la app Sentinel Guard

La app Sentinel Guard sirve para controlar y vigilar tu alarma desde el telefono, en Android e iOS. Desde la app puedes:

- Armar y desarmar el sistema, o activar la alarma (sirena) manualmente.
- Ver el estado de cada dispositivo en tiempo real: senal WiFi, sensores LoRa y tiempo activo.
- Dar de alta (agregar) un dispositivo nuevo, cambiarle el nombre o borrarlo.
- Programar horarios de armado y desarmado automatico.
- Configurar la bengala, el tiempo de salida y los IDs de Telegram que reciben los avisos.
- Recibir notificaciones push cuando salta la alarma o un sensor deja de responder.
- Preguntar dudas a Senti, el asistente, con el boton flotante.

La app es una de las tres formas de controlar Sentinel Guard; las otras son el bot de Telegram y el teclado fisico.

## Como doy de alta, agrego, vinculo, registro o emparejo un dispositivo o equipo nuevo?

Si te preguntas como vinculo un dispositivo, como registro un dispositivo, como agrego, añado o emparejo mi equipo, o como doy de alta un dispositivo nuevo (el Master o central del equipo): se hace desde la app Sentinel Guard por Bluetooth. Antes de empezar ten a mano tu red WiFi de 2.4 GHz con su contraseña y, si quieres recibir avisos, tu ID de Telegram.

1. En la app, pulsa "Agregar" en la barra inferior (o el icono + de la pantalla Inicio).
2. Pon el equipo en modo emparejamiento: busca el orificio trasero del Master, inserta un clip, mantén presionado de 5 a 8 segundos, hasta escuchar un pitido; no llegues a 10 segundos (eso borra el equipo con un reset de fabrica).
3. Acercate al dispositivo. El Bluetooth alcanza unos 10 metros.
4. Cuando aparezca "Sentinel Master", tocalo. En la pantalla "Configurar dispositivo" (Paso 2 de 3) ingresa el nombre de tu red WiFi (de la lista o con "Escribirla a mano..."), su contraseña, tu ID de Telegram en "Avisos por Telegram (opcional)" y el "Nombre del dispositivo". Pulsa "Confirmar".
5. El Master se conecta a WiFi, queda registrado en tu cuenta y se reinicia. La app termina con "CONFIGURACION COMPLETA".

### Tiempo para emparejar y modulos del kit

Desde el pitido tienes 5 minutos para emparejar el equipo. Si se pasa ese tiempo, el Master sale del modo emparejamiento y se reinicia solo; vuelve a ponerlo en modo emparejamiento con el clip. Los sensores, la bengala y el teclado no vienen vinculados de fabrica: al encender cada uno, el Master lo deja en espera y hay que autorizarlo una vez desde la app o Telegram (ver "Que es un sensor nuevo o en cuarentena?"). La sirena no necesita autorizacion.

La guia detallada esta en "Configuracion del Master via Bluetooth (BLE)". Si el Bluetooth no encuentra el equipo, revisa "BLE no detecta el dispositivo" en Solucion de Problemas.

## Cuantos sensores o modulos puedo vincular?

La capacidad del equipo esta limitada a un maximo de 5 modulos vinculados en total (sensores, teclado y bengala). Si desvinculas uno y quieres volver a vincularlo, apagalo y enciendelo otra vez: llega de inmediato el aviso de vinculacion.

## Cuantos dispositivos puedo tener?

Puedes tener multiples dispositivos en una misma cuenta. Cada dispositivo se vincula individualmente mediante Bluetooth (BLE). Todos se controlan desde la misma app Sentinel Guard y desde Telegram.

## Funciona sin internet?

Parcialmente. Sin internet el Master sigue vigilando: los sensores, la sirena y el teclado hablan directo con el Master, y ejecuta los horarios programados por su cuenta con la hora que tomo de internet. Si el Master se reinicia sin internet, no ejecuta horarios hasta recuperar la hora. Sin internet no recibiras notificaciones ni podras controlar el sistema a distancia desde la app o Telegram. Estando en casa, la app del dueño puede armar y desarmar hablando directo con una central actualizada, por la WiFi de la casa o por la red propia de la central (el telefono puede pedirte permiso para unirse); el teclado tambien funciona sin internet.

## Puedo usar el bot en un grupo de Telegram?

Si, pero con limitaciones. El grupo solo recibe notificaciones de alerta (alarma activada, sensores, etc.). Los comandos de control solo funcionan en chat privado con el bot. El ID del grupo se pone en la app: en "CHATID GRUPAL" al emparejar, o en la ficha del equipo con "Agregar usuario o grupo". Para saberlo, escribe /id dentro del grupo.

## Que pasa si se va la luz?

El Master, la sirena y la bengala necesitan alimentacion electrica continua para funcionar. Los sensores LoRa funcionan con bateria propia y seguiran operando. Si se va la luz, el Master se desconecta, pero al volver la electricidad se reconecta automaticamente y retoma su operacion normal: recuerda si estaba armado, su red WiFi, el modo de bengala y el horario.

## Cuanto alcance tiene el sistema?

Los modulos LoRa tienen los siguientes alcances aproximados:

- Espacio abierto: hasta 50 metros.
- A traves de madera: hasta 35 metros.
- A traves de ladrillo o block: hasta 20 metros.
- A traves de metal: hasta 5 metros.

## Puedo tener varios usuarios?

Si, de dos formas:

- **En la app (desde la version 8.2):** el dueño comparte la central con su familia en la ficha del equipo, en "Personas con acceso" > "Invitar" (codigo QR de 15 minutos) o "Invitar por WhatsApp" (codigo de 24 horas). La otra persona entra con su propia cuenta y toca "Tengo un codigo". Hasta 10 personas por central; pueden armar, desarmar y pedir panico, y al dueño le llega un aviso con el nombre de quien lo hizo.
- **En Telegram:** el administrador agrega usuarios con /adduser, o el dueño pone su Chat ID en la ficha del equipo en la app. Cada equipo admite hasta 3 destinatarios de Telegram: 2 usuarios y 1 grupo; con un grupo pueden enterarse mas personas.

## Como comparto mi central con mi familia?

Desde la version 8.2 de la app: abre la ficha de la central ("Ver detalles y ajustes"), baja a "Personas con acceso" y toca "Invitar". Si la persona esta contigo, que escanee el QR con "Tengo un codigo" en la pantalla de Inicio de su app (vence en 15 minutos). Si no, usa "Invitar por WhatsApp", que manda un codigo que vence en 24 horas. Para quitar a alguien, toca "Quitar" junto a su nombre; un miembro puede irse con "Salir de esta central".

## Como instalo la app en Android o en iPhone?

Con los codigos QR de la guia rapida impresa de la caja: en iPhone te lleva a la App Store; en Android, a una carpeta de descarga con el instalador de la app y el manual completo. Al abrirla, acepta los permisos de Bluetooth y notificaciones. Detalle en "Instalar la app Sentinel Guard (Android e iOS)".

## Como vinculo mi Telegram con la app?

En la app, Perfil > "Chat ID de Telegram" > "Abrir el bot". En Telegram pulsa "Iniciar": el bot te confirma y, al volver a la app, tu Chat ID aparece solo (si no, toca "Comprobar ahora"). Tambien puedes enviar /id al bot y escribir el numero a mano.

## Como se cuanto dura la bateria de los sensores?

Los sensores LoRa son de bajo consumo energetico. La duracion de la bateria depende del modelo del sensor y la frecuencia de uso. El sistema no mide el nivel de bateria, pero con el comando /sensores en Telegram puedes ver cada sensor, su senal y hace cuanto se escucho por ultima vez; un sensor que lleva mucho sin oirse puede tener la bateria agotada.

## Como agrego, vinculo o autorizo un sensor nuevo? Que es un sensor nuevo o en cuarentena?

Para agregar un sensor (movimiento o puerta), la bengala o el teclado: enciendelo con el Master ya conectado y autorizalo cuando te llegue el aviso "Sensor nuevo". No se hace por Bluetooth ni desde "Agregar": eso es solo para el Master.

Por seguridad, cuando el Master escucha un sensor LoRa que no conoce, no lo deja disparar la alarma hasta que el dueño lo autorice. Al dueño le llega una notificacion "Sensor nuevo" y un mensaje privado de Telegram con botones. Se autoriza de dos formas:
- En la app: ficha del equipo > "Sensores nuevos" > "Autorizar".
- En Telegram: con el boton "Autorizar" del aviso, o con /sensores y su boton "Autorizar".

### Como deshago o recupero un sensor que ignore? (le di "Ignorar" por error o no lo reconozco)

"Ignorar" (en el aviso de Telegram y, en las versiones nuevas de la app, junto a "Autorizar") no lo borra: ese sensor sigue sin poder disparar la alarma, no te vuelve a avisar y pasa a la lista "Ignorados" de la ficha del equipo (versiones nuevas de la app). Si fue un error, autorizalo desde ahi ("Ignorados" > "Autorizar"), en "Sensores nuevos" si tu app aun no tiene "Ignorados", o en Telegram con /sensores y su boton "Autorizar". No se acumulan: el Master guarda como maximo 5 sensores en espera y, si llega otro, olvida el mas viejo.

Autorizalo solo si acabas de instalar ese sensor tu. Si la app o Telegram dicen que la central ya no lo tiene en espera (pasa si el Master se reinicio o si llegaron varios sensores nuevos a la vez), apaga y enciende el sensor para que vuelva a pedir permiso.

## Como elimino o renombro un sensor?

- **Eliminar**: en la app, ficha del equipo > "Sensores LoRa" > papelera; o en Telegram con /sensores y el boton "Eliminar" del sensor (solo el dueño, en chat privado). Pide confirmacion ("Si, eliminar") porque esa zona deja de vigilarse. Si el sensor sigue encendido, la proxima vez que se active volvera a pedir permiso como sensor nuevo; para quitarlo del todo, apagalo o quitale la bateria.
- **Renombrar**: solo desde la app, con el lapiz junto al sensor (hasta 32 caracteres, se permiten acentos y ñ). El nombre es el que sale en los avisos de alarma.
Al dueño siempre le llega un mensaje privado cuando se elimina o renombra un sensor, para que se entere si lo hizo otra persona.

## Que significa que un sensor esta "Offline"?

Cada sensor avisa al Master que sigue vivo una vez al dia. Si pasan mas de 25 horas sin saber de el, el Master lo marca fuera de linea y llega la notificacion "Sensor Offline". Suele ser bateria agotada, el sensor fuera de alcance o apagado. Revisa la bateria y la distancia al Master.

## Es seguro el sistema?

Si. La comunicacion de la central con la nube va cifrada, y las ordenes que la app del dueño manda directo a la central en casa van firmadas, para que nadie mas pueda darlas. Tus datos se guardan en la nube y solo se accede a ellos con tu cuenta. Un sensor nuevo no puede disparar la alarma hasta que el dueño lo autoriza. El teclado fisico tiene proteccion anti-intrusion: despues de 5 intentos fallidos de contrasena, se bloquea durante 10 minutos.

## Puedo cambiar el nombre de un dispositivo?

Si. Desde la app, en la pantalla Inicio toca el equipo ("Ver detalles y ajustes"), luego "Editar", cambia "Nombre del equipo" y toca "Guardar cambios".

## Que es el tiempo de salida?

Es el periodo que tienes para salir del area protegida despues de armar el sistema. Por defecto es de 60 segundos y se cambia en la ficha del equipo ("Editar" > "Tiempo de salida"), entre 10 y 180 segundos. Si eliges menos de 10, no se aplica: el Master conserva el valor que tenia. Durante este tiempo el Master emite pitidos intermitentes que se aceleran gradualmente y cierra con un pitido final largo; los sensores no disparan la alarma, permitiendote salir sin activarla. No hay tiempo de entrada: al volver, desarma antes de entrar.

## Como desvinculo, quito o borro un dispositivo?

Si te preguntas como desvinculo un dispositivo, como borro un dispositivo, como quito un equipo o como elimino un equipo de mi cuenta, hay dos cosas distintas:

- **Borrar el equipo de la app**: abre la ficha del equipo y toca "Borrar dispositivo", luego "Eliminar". Se borra el equipo de tu cuenta y su configuracion en la nube: listas de cuentas, destinatarios de Telegram y horarios. Ademas se manda a la central la orden de apagar su horario; si esta desconectada, se le manda en cuanto vuelva a conectarse, aunque pasen dias. En los equipos actualizados (octubre de 2026 en adelante), si la central esta conectada al borrarla (o en cuanto se reinicie), tambien olvida su horario, tiempo de salida y modo de bengala; conserva la WiFi y su nombre. En un equipo sin actualizar, la memoria local del Master (nombre, tiempo de salida y modo de bengala) no se borra. Para dejarla limpia del todo, haz el reset de fabrica (clip 10 segundos o mas). El equipo sigue funcionando, pero para volver a controlarlo desde la app hay que emparejarlo otra vez por Bluetooth (pestaña "Agregar", clip de 5 a 8 segundos hasta el pitido). Solo el dueño de la central puede borrarla con toda su configuracion. Si la central ya es de otra cuenta (en la app sale como "Error al cargar"), "Borrar dispositivo" solo la quita de tu lista, sin tocar la central ni la cuenta de su dueño.
- **Quitar solo tu Telegram**: el comando /desvincular quita tu chat de los destinatarios de un equipo. Dejas de recibir sus avisos por Telegram y de controlarlo desde ahi, pero el equipo sigue en la app. Para volver, pide al administrador un nuevo codigo con /adduser, o que el dueño vuelva a poner tu Chat ID en la ficha del equipo.

## Puedo programar horarios diferentes por dispositivo?

Si. Cada equipo tiene su propio horario. En la pestaña Horarios eliges el "Equipo"; con "Todos mis equipos" se guarda el mismo horario en cada uno. En Telegram, /horarios pregunta primero sobre que equipo actuar.

## Como consigo mi Chat ID o ID de Telegram?

Envia /id al bot de Sentinel Guard (@esp32_space_bot) por chat privado: contesta "Tu Chat ID es: ..." con tu numero. En la app, el boton "Obtenerlo ahora" de la pantalla Agregar abre el bot directamente. Para el ID de un grupo, agrega el bot al grupo y escribe /id dentro del grupo: el numero empieza por -.

Tu Chat ID se pone en la app en Perfil > "Chat ID de Telegram", en "Avisos por Telegram (opcional)" al emparejar, o en la ficha del equipo con "Agregar usuario o grupo".

## Que pasa si mantengo el clip mas de 10 segundos (reset de fabrica)?

Con el clip presionado de 5 a 8 segundos el Master emite un pitido y entra en modo emparejamiento: suelta en ese momento. Si sigues pulsando hasta 10 segundos o mas, hace un reset de fabrica: borra la red WiFi, el nombre, el modo de bengala, el tiempo de salida, los horarios y el estado de armado guardados en el Master, y se reinicia. Despues hay que emparejarlo otra vez desde la app.
