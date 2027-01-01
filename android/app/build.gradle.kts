plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}
android {
    namespace = "ru.stabilnoitochka.spotifyadmute"
    compileSdk = 34
    defaultConfig {
        applicationId = "ru.stabilnoitochka.spotifyadmute"
        minSdk = 26
        targetSdk = 34
        versionCode = 2
        versionName = "1.0.2"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}
dependencies {
    testImplementation("junit:junit:4.13.2")
}
