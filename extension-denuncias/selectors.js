// Etiquetas utilizadas por el flujo existente de SmartPost. Ajustar acá si Provincia modifica el formulario.
const SMARTPOST_FIELDS = [
  {section:'driver',key:'surname',labels:['Apellido']},
  {section:'driver',key:'name',labels:['Nombre']},
  {section:'driver',key:'dni',labels:['Número de Documento','Numero de Documento']},
  {section:'driver',key:'birth_date',labels:['Fecha de nacimiento']},
  {section:'driver',key:'phone_prefix',labels:['Prefijo Teléfono','Prefijo Telefono']},
  {section:'driver',key:'phone_number',labels:['Número Teléfono','Numero Telefono']},
  {section:'driver',key:'email',labels:['Correo Electrónico','Correo Electronico']},
  {section:'incident',key:'date',labels:['Fecha del hecho']},
  {section:'incident',key:'time',labels:['Hora del hecho']},
  {section:'incident',key:'partido',labels:['Partido'],manualSuggestion:true},
  {section:'incident',key:'locality',labels:['Localidad/Barrio'],manualSuggestion:true},
  {section:'incident',key:'street',labels:['Calle']},
  {section:'incident',key:'number',labels:['Número','Numero']},
  {section:'incident',key:'corner',labels:['Esquina más cercana','Esquina mas cercana']},
  {section:'incident',key:'location_detail',labels:['Detalle de la ubicación','Detalle de la ubicacion']},
  {section:'root',key:'narrative',labels:['Detalle de los hechos ocurridos']}
];
const SMARTPOST_WRAPPERS = 'mat-form-field,.mat-mdc-form-field,.mat-form-field,.form-group,.input-group';
const SMARTPOST_GENDER_OPTIONS = ['Masculino','Femenino'];
