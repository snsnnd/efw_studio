#ifndef APP_H
#define APP_H

void App_Init(void);
void App_ContextInit(void);
void App_HandleInputEvents(void);
void App_ServiceTick(void);
void App_ControlTick(void);
void App_LineControlTick(void);
void App_EncoderTick(void);
void App_MotorTick(void);
void App_DisplayTick(void);
void App_TelemetryTick(void);

#endif
