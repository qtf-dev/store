#include "logger.h"
#include "usb_app.h"
#include "usb_conf.h"
#include "usbd_int.h"
#include "cdc_class.h"
#include "cdc_desc.h"
#include "string.h"
#include "system.h"

/**
 * @brief USB CDC 日志缓冲区大小。
 */
#define USB_LOG_BUFFER_SIZE 1024U

/**
 * @brief USB CDC 单次提交发送的数据块大小。
 */
#define USB_LOG_TX_CHUNK_SIZE 128U


struct USBLogStruct{
    uint8_t usbLogBuffer[USB_LOG_BUFFER_SIZE];
    ring_buffer_t usbLogRB;
    LoggerPortType usbLogPort;
    LoggerType usbLogger;
    usbd_core_type usbCoreDev;
    uint8_t usbLogTxBuffer[USB_LOG_TX_CHUNK_SIZE];
}USBLogHandle;

//struct USBLogStruct ;

static volatile bool s_usbLogTxPending = false;
static volatile bool s_usbLogTxBusy = false;



/**
 * @brief 通知 USB CDC 日志发送器开始或继续发送。
 *
 * @details
 * 该函数不会调用 USB 发送 API，也不会等待 USB 完成。
 * 裸机项目中只设置发送待处理标志，随后由主循环调用 USB_Log_Service()；
 * RTOS 项目可以将这里替换为任务通知、事件组等机制。
 *
 * @param[in] ctx 用户上下文，本示例未使用。
 */
static inline void USB_Log_Kick(void *ctx)
{
    (void)ctx;
    s_usbLogTxPending = true;
}


const LoggerPortConfigType portCFG =
{
    .rb = &USBLogHandle.usbLogRB,
    .buffer = USBLogHandle.usbLogBuffer,
    .capacity = sizeof(USBLogHandle.usbLogBuffer),
    .element_size = 1U,
    .overwrite = true,
    .tx_kick = USB_Log_Kick,
    .tx_ctx = NULL,
};

LoggerConfig_T loggerCFG =
{
    .level = LOG_LEVEL_DEBUG,
    .timestamp = NULL,
    .timestamp_ctx = NULL,
};

/**
 * @brief 初始化 USB CDC Logger。
 *
 * @details
 * LoggerPort_Init() 内部会自动初始化 RingBuffer，因此应用层不需要再
 * 单独调用 ring_buffer_init()。
 */
void USB_Log_Init(void)
{

    /* 初始化 AT32 USB FS CDC 设备。 */
    usbd_core_init(&USBLogHandle.usbCoreDev,
        USB,
        &cdc_class_handler,
        &cdc_desc_handler,
        0);
    /* 使能 USB 上拉，并将设备连接到主机。 */
    usbd_connect(&USBLogHandle.usbCoreDev);

    USBLogHandle.usbLogger.port = &USBLogHandle.usbLogPort;
    USBLogHandle.usbLogger.config = &loggerCFG;
    /* 初始化USB_LOG */
    Logger_Init(&USBLogHandle.usbLogger, &portCFG, NULL);
}

/**
 * @brief USB CDC 日志发送服务函数。
 *
 * @details
 * 该函数应放在裸机主循环、FreeRTOS 发送任务，或者其他合适的发送执行
 * 上下文中调用。发送接口必须满足“调用者提供的数据不会在调用返回后
 * 被继续异步引用”的约束；如果底层 USB 驱动会持有数据指针，则应增加
 * TX 完成回调并将 s_usbLogTxBusy 的生命周期绑定到 TX 完成事件。
 */
void USB_Log_Service(void)
{
    uint16_t length;

    if (!s_usbLogTxPending || s_usbLogTxBusy)
    {
        return;
    }

    if (LoggerPort_IsEmpty(&USBLogHandle.usbLogPort))
    {
        s_usbLogTxPending = false;
        return;
    }

    length = LoggerPort_Read(&USBLogHandle.usbLogPort, USBLogHandle.usbLogBuffer, sizeof(USBLogHandle.usbLogBuffer));
    if (length == 0U)
    {
        s_usbLogTxPending = false;
        return;
    }

    s_usbLogTxBusy = true;

    /*
     * 这里使用你的 AT32 USB CDC 发送接口。
     * 对于同步接受数据的实现，可以直接在这里提交一整个数据块。
     */
    if (usb_vcp_send_data(&USBLogHandle.usbCoreDev,
                          USBLogHandle.usbLogBuffer,
                          (uint16_t)length) == SUCCESS)
    {
        s_usbLogTxBusy = false;
        s_usbLogTxPending = !LoggerPort_IsEmpty(&USBLogHandle.usbLogPort);
    }
    else
    {
        /* 发送失败时暂时恢复为可再次尝试的状态。 */
        s_usbLogTxBusy = false;
        s_usbLogTxPending = true;
    }
}

/**
 * @brief USB CDC 中断服务函数。
 *
 * @details
 * 本函数通常由启动文件或中断向量表直接关联。
 */
void usbfs_irq_handler(void)
{
    usbd_irq_handler(&USBLogHandle.usbCoreDev);
}

/**
 * @brief USB CDC 延时函数。
 *
 * @param[in] ms 延时时间，单位为毫秒。
 */
void usb_delay_ms(uint32_t ms)
{
    delay_ms(ms);
}

/**
 * @brief USB Logger 使用示例。
 */
void USB_Log_Example(void)
{
    float sample[3U] = {1.0f, 2.0f, 3.0f};

    LOG_I("USB CDC Logger 初始化完成\r\n");
    LOG_W("测试警告，value=%d\r\n", 123);
    Logger_PlotJustFloat(&USBLogHandle.usbLogger, -1, sample, 3U);
}
